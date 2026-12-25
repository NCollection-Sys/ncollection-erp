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
                                  domain=[('direction', '=', 'owner'), ('state', '=', 'approved')])
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(required=True, default=fields.Date.context_today)
    method = fields.Selection(METHODS, readonly=True, copy=False)
    manual_percent = fields.Float(string='Approved progress %', help="Used only by the approved-percentage method.")
    earned = fields.Monetary(string='Earned to date', readonly=True, copy=False)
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

    def _last(self):
        return self.sudo().search([('contract_id', '=', self.contract_id.id), ('state', '=', 'approved'),
                                   ('id', '!=', self.id)], order='date desc, id desc', limit=1)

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
        value = contract.currency_id._convert(contract.revised_amount, currency, company, this.date)
        if method == 'output':
            certified = sum(contract.certificate_ids.filtered(
                lambda c: c.state == 'approved' and c.date <= this.date).mapped('gross_amount'))
            earned = contract.currency_id._convert(certified, currency, company, this.date)
        elif method == 'accepted':
            lines = self.env['ncollection.construction.measurement.line'].sudo().search([
                ('contract_id', '=', contract.id), ('measurement_id.state', '=', 'approved'),
                ('date', '<=', this.date)])
            work = sum(line.accepted_qty * line.item_id.unit_price for line in lines)
            earned = contract.currency_id._convert(work, currency, company, this.date)
        elif method == 'cost':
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
        previous, last = 0.0, this._last()
        if last:
            previous = last.earned
        earned = currency.round(earned)
        return {'policy': policy, 'method': method, 'earned': earned, 'billed': billed, 'previous': previous,
                'revenue': currency.round(earned - previous), 'asset_after': max(earned - billed, 0.0),
                'liability_after': max(billed - earned, 0.0), 'asset_before': last.asset_after}

    def action_compute(self):
        for record in self:
            record._require_editable()
            data = record._measure()
            record.sudo().write({k: data[k] for k in (
                'method', 'earned', 'billed', 'previous', 'revenue', 'asset_after', 'liability_after')})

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
        self.write({k: data[k] for k in ('method', 'earned', 'billed', 'previous', 'revenue', 'asset_after',
                                         'liability_after')})
        policy, currency = data['policy'], self.currency_id
        analytic = {str(self.project_id.account_id.id): 100.0} if self.project_id.account_id else False
        liability_now = data['billed'] - data['previous'] + data['asset_before']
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
