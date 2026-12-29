# -*- coding: utf-8 -*-
"""Revenue recognised over time, when the approved policy says so.

    R  revenue earned so far           B  billed so far (credited to the contract liability by the invoices)
    contract asset      = max(R - B, 0)
    contract liability  = max(B - R, 0)

One entry moves the three accounts from where they are to where they should be, so billing 250 against 300 earned
shows an asset of 50, and billing 380 later turns it into a liability of 80 without touching revenue. A measure of
progress the company did not approve is never applied."""
from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from .policy import METHODS


class ConstructionRecognition(models.Model):
    _name = 'ncollection.construction.recognition'
    _inherit = ['ncollection.construction.workflow']
    _description = 'Revenue recognition'
    _order = 'contract_id, date desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    contract_id = fields.Many2one('ncollection.construction.contract', required=True, index=True, ondelete='restrict',
                                  domain=[('direction', '=', 'owner'), ('state', 'in', ('approved', 'completed'))])
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(required=True, default=fields.Date.context_today)
    method = fields.Selection(METHODS, readonly=True, copy=False)
    manual_percent = fields.Float(string='Approved progress %', help="Used only by the approved-percentage method.")
    earned = fields.Monetary(string='Earned to date', readonly=True, copy=False)
    opening_amount = fields.Monetary(
        string='Recognised before this system', compute='_compute_opening', store=True, readonly=False,
        help="Revenue already in the books when the contract's history was brought in. It is not recognised again.")
    billed = fields.Monetary(string='Billed to date', readonly=True, copy=False)
    previous = fields.Monetary(string='Recognised before', readonly=True, copy=False)
    revenue = fields.Monetary(string='Revenue of the period', readonly=True, copy=False)
    asset_after = fields.Monetary(string='Contract asset', readonly=True, copy=False)
    liability_after = fields.Monetary(string='Contract liability', readonly=True, copy=False)
    basis = fields.Text(required=True, help="What the measure of progress rests on.")
    move_id = fields.Many2one('account.move', string='Entry', readonly=True, copy=False)

    @api.depends('contract_id.name', 'date')
    def _compute_name(self):
        for record in self:
            record.name = '%s %s' % (record.contract_id.name or '', record.date or '')

    @api.depends('contract_id')
    def _compute_opening(self):
        for record in self:
            contract, last = record.contract_id.sudo(), record._last()
            record.opening_amount = last.opening_amount if last else contract._net_of_tax(
                sum(contract.certificate_ids.filtered(
                    lambda c: c.is_opening and c.state == 'approved').mapped('gross_amount')))

    def _opening_confirmed(self, contract):
        """The opening balance was approved after these were drafted: they start from it. After one is approved it is
        too late: its entry holds revenue the opening balance says was already in the books."""
        self._refuse_late_opening(contract)
        self.sudo().search([('contract_id', '=', contract.id), ('state', 'in', ('draft', 'submitted', 'rejected'))]
                           )._compute_opening()

    @api.model
    def _refuse_late_opening(self, contract):
        booked = self.sudo().search([('contract_id', '=', contract.id), ('state', '=', 'approved')], limit=1)
        if booked:
            raise UserError(self.env._("Revenue was already recognised by %s. Cancel it, bring in the history, then "
                                       "recognise again.", booked.name))

    def _others(self):
        return self.sudo().search([('contract_id', '=', self.contract_id.id), ('state', '=', 'approved'),
                                   ('id', '!=', self._origin.id)])

    def _last(self):
        return self.sudo().search([('contract_id', '=', self.contract_id.id), ('state', '=', 'approved'),
                                   ('id', '!=', self._origin.id)], order='date desc, id desc', limit=1)

    def _measure(self):
        """The figures as of the document's date, in company currency."""
        self.ensure_one()
        this, contract = self.sudo(), self.sudo().contract_id
        company, currency = this.company_id, this.company_id.currency_id
        policy = self.env['ncollection.construction.policy']._for(
            company, this.date, 'contract_asset_account_id', 'contract_liability_account_id', 'revenue_account_id',
            'journal_id')
        method = policy.recognition_method
        if method == 'invoice':
            raise UserError(self.env._("The approved policy recognises revenue when it is invoiced."))
        if contract.currency_id != currency:
            raise UserError(self.env._(
                "Revenue over time is measured in the company's currency. %s is in another one, so its accountant "
                "records it with a journal entry.", contract.name))
        waiting = contract.certificate_ids.filtered(
            lambda c: c.is_opening and c.state not in ('approved', 'cancelled'))
        if waiting:
            raise UserError(self.env._("Approve or cancel the opening balance %s first.", waiting[0].name))
        value = contract._net_of_tax(contract._value_at(this.date))
        if method == 'output':
            earned = contract._net_of_tax(sum(contract.certificate_ids.filtered(
                lambda c: c.state == 'approved' and c.date <= this.date).mapped('gross_amount')))
        elif method == 'accepted':
            lines = self.env['ncollection.construction.measurement.line'].sudo().search([
                ('contract_id', '=', contract.id), ('measurement_id.state', '=', 'approved'),
                ('date', '<=', this.date)])
            work = 0.0
            for day, done in lines.grouped('date').items():         # at the price of the day it was done
                prices = {row.item_id: row.unit_price for row in contract._boq_at(day).line_ids if row.item_id}
                work += sum(x.accepted_qty * prices.get(x.item_id, x.item_id.unit_price) for x in done)
            earned = contract._net_of_tax(work)
        elif method == 'cost':
            if len(this.project_id.nc_contract_ids.filtered(lambda c: c.direction == 'owner' and c._is_live())) > 1:
                raise UserError(self.env._(
                    "Cost to cost needs one owner contract per project: the costs of %s belong to several.",
                    this.project_id.name))
            costs = self.env['ncollection.construction.cost']._summary(this.project_id, this.date)
            if not costs['forecast_known']:
                raise UserError(self.env._(
                    "Cost to cost needs an approved budget or an approved estimate of the remaining cost."))
            earned = value * min(costs['actual'] / costs['forecast'], 1.0) if costs['forecast'] else 0.0
        else:
            if not 0 <= this.manual_percent <= 100:
                raise UserError(self.env._("Progress is between 0 and 100%."))
            earned = value * this.manual_percent / 100.0
        # what the invoices really put on the liability account, credit notes included
        lines = contract.certificate_ids.move_id.filtered(
            lambda m: m.state == 'posted' and m.date <= this.date).line_ids
        billed = -sum(lines.filtered(lambda x: x.account_id == policy.contract_liability_account_id).mapped('balance'))
        # what an invoice put straight into revenue, under an earlier policy, is not recognised again
        revenue_accounts = self.env['ncollection.construction.policy'].sudo().search(
            [('company_id', '=', company.id), ('state', '=', 'approved')]).revenue_account_id
        direct = -sum(lines.filtered(lambda x: x.account_id in revenue_accounts).mapped('balance'))
        others, last = this._others(), this._last()
        recognised = sum(others.mapped('revenue'))
        # one opening figure for the whole contract: the first recognition approved settles it
        opening = last.opening_amount if last else this.opening_amount
        before = direct + opening
        earned = currency.round(earned)
        own = currency.round(earned - before)       # what recognition entries have to hold after this one
        return {'policy': policy, 'method': method, 'opening_amount': opening, 'earned': earned, 'billed': billed,
                'previous': currency.round(recognised + before), 'recognised': recognised,
                'revenue': currency.round(own - recognised), 'asset_after': max(own - billed, 0.0),
                'liability_after': max(billed - own, 0.0), 'asset_before': last.asset_after}

    def action_compute(self):
        self._require_group('accountant')
        self.check_access('write')
        for record in self:
            record._require_editable()
            data = record._measure()
            record.sudo().write({k: data[k] for k in (
                'method', 'opening_amount', 'earned', 'billed', 'previous', 'revenue', 'asset_after',
                'liability_after')})

    def _approval_amount(self):
        return self.revenue

    def _check_ready(self):
        last = self._last()
        if last and self.date < last.date:
            raise UserError(self.env._("Revenue was already recognised up to %s.", last.date))
        self.action_compute()

    def _before_approved(self):
        self.contract_id._construction_lock()
        data = self._measure()
        self.write({k: data[k] for k in ('method', 'opening_amount', 'earned', 'billed', 'previous', 'revenue',
                                         'asset_after', 'liability_after')})
        policy, currency = data['policy'], self.currency_id
        analytic = {str(self.project_id.account_id.id): 100.0} if self.project_id.account_id else False
        liability_now = data['billed'] - data['recognised'] + data['asset_before']
        amounts = [(policy.contract_liability_account_id, liability_now - data['liability_after'], False),
                   (policy.contract_asset_account_id, data['asset_after'] - data['asset_before'], False),
                   (policy.revenue_account_id, -data['revenue'], analytic)]
        lines = [Command.create({
            'account_id': account.id, 'partner_id': self.contract_id.partner_id.id, 'name': self.name,
            'debit': max(currency.round(amount), 0.0), 'credit': max(-currency.round(amount), 0.0),
            'analytic_distribution': distribution}) for account, amount, distribution in amounts
            if not currency.is_zero(amount)]
        if lines:
            self.move_id = self.env['ncollection.construction.posting']._post_entry(
                self, 'recognition', policy.journal_id, self.date, lines)

    def _before_cancel(self):
        if self.state != 'approved':
            return
        if self.search_count([('contract_id', '=', self.contract_id.id), ('state', '=', 'approved'),
                              ('id', '!=', self.id),
                              '|', ('date', '>', self.date), '&', ('date', '=', self.date), ('id', '>', self.id)],
                             limit=1):
            raise UserError(self.env._("Cancel the later recognitions first."))
        self.env['ncollection.construction.posting']._reverse_entry(self, 'recognition')
