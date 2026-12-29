# -*- coding: utf-8 -*-
"""Tax returns: one record per tax period, from the first check to the payment.

The figures are the VAT on posted journal items of the period (Odoo's ``tax_line_id``), read again on every refresh
until the return is submitted and frozen then. Submitting sets Odoo's Tax Return Lock Date to the end of the period,
so nothing dated inside it can change what was declared. The closing entry moves the period's VAT from the tax accounts
to the payable / receivable of each tax group; a tax group with Automatic VAT Settlement needs none and gets none."""
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class NcTaxReturn(models.Model):
    _name = 'ncollection.tax.return'
    _description = 'Tax Return'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_to desc, id desc'
    _check_company_auto = True

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date_from = fields.Date(string='From', required=True, tracking=True,
                            default=lambda self: self._default_period()[0])
    date_to = fields.Date(string='To', required=True, tracking=True, default=lambda self: self._default_period()[1])
    date_deadline = fields.Date(string='Due Date', compute='_compute_deadline', store=True, readonly=False)
    state = fields.Selection(
        [('draft', 'To Review'), ('reviewed', 'Reviewed'), ('submitted', 'Submitted'), ('paid', 'Paid')],
        default='draft', required=True, readonly=True, tracking=True, copy=False)
    tax_output = fields.Monetary(string='Tax on Sales', readonly=True, copy=False)
    tax_input = fields.Monetary(string='Tax on Purchases', readonly=True, copy=False)
    tax_net = fields.Monetary(string='To Pay', readonly=True, copy=False, tracking=True,
                              help="Tax on sales less tax on purchases. A negative figure is a refund.")
    check_ids = fields.One2many('ncollection.tax.return.check', 'return_id', string='Checks', copy=False)
    move_id = fields.Many2one('account.move', string='Closing Entry', readonly=True, copy=False)
    reference = fields.Char(string='Reference of the Authority', tracking=True, copy=False)
    previous_lock = fields.Date(readonly=True, copy=False)
    note = fields.Html()

    @api.model
    def _default_period(self):
        """The quarter after the latest return, or the last finished quarter."""
        last = self.search([('company_id', '=', self.env.company.id)], limit=1)
        if last:
            start = last.date_to + relativedelta(days=1)
            months = max(1, round((last.date_to - last.date_from).days / 30.4))
        else:
            today = fields.Date.context_today(self)
            start = today.replace(day=1, month=(today.month - 1) // 3 * 3 + 1) - relativedelta(months=3)
            months = 3
        return start, start + relativedelta(months=months, days=-1)

    @api.depends('date_from', 'date_to')
    def _compute_name(self):
        for ret in self:
            ret.name = ret.date_from and ret.date_to and self.env._(
                "Tax return %(start)s to %(end)s", start=ret.date_from, end=ret.date_to)

    @api.depends('date_to')
    def _compute_deadline(self):
        for ret in self:
            # the 28th of the month after the period (FTA, VAT Executive Regulation Art. 64); may be changed
            ret.date_deadline = ret.date_to and ret.date_to + relativedelta(months=1, day=28)

    @api.constrains('date_from', 'date_to', 'company_id')
    def _check_period(self):
        for ret in self:
            if ret.date_to < ret.date_from:
                raise ValidationError(self.env._("The period ends before it starts."))
            if self.search_count([('id', '!=', ret.id), ('company_id', '=', ret.company_id.id),
                                  ('date_from', '<=', ret.date_to), ('date_to', '>=', ret.date_from)], limit=1):
                raise ValidationError(self.env._("Another tax return already covers a part of this period."))

    @api.model_create_multi
    def create(self, vals_list):
        returns = super().create([
            dict(vals, state='draft', tax_output=0.0, tax_input=0.0, tax_net=0.0, move_id=False, previous_lock=False)
            for vals in vals_list])
        returns.action_refresh()
        return returns

    def write(self, vals):
        if {'date_from', 'date_to', 'company_id'} & vals.keys() and any(r.state != 'draft' for r in self):
            raise UserError(self.env._("The period of a reviewed tax return no longer changes."))
        if {'state', 'tax_output', 'tax_input', 'tax_net', 'move_id', 'previous_lock'} & vals.keys() \
                and not self.env.su:
            raise AccessError(self.env._("Use the buttons of the tax return."))
        res = super().write(vals)
        if {'date_from', 'date_to'} & vals.keys():
            self.action_refresh()
        return res

    def _step(self, vals):
        # the buttons are hidden from read-only accountants; this is what refuses them
        self.check_access('write')
        return self.sudo().write(vals)

    # ------------------------------------------------------------ figures
    def _nc_tax_domain(self):
        self.ensure_one()
        return [('company_id', '=', self.company_id.id), ('parent_state', '=', 'posted'), ('tax_line_id', '!=', False),
                ('date', '>=', self.date_from), ('date', '<=', self.date_to)]

    def action_refresh(self):
        self.check_access('write')
        Line = self.env['account.move.line']
        for ret in self:
            if ret.state not in ('draft', 'reviewed'):
                raise UserError(self.env._("A submitted return keeps the figures that were declared."))
            sums = defaultdict(float)
            for tax, balance in Line._read_group(ret._nc_tax_domain(), ['tax_line_id'], ['balance:sum']):
                sums[tax.type_tax_use] += balance
            output, inputs = -sums['sale'], sums['purchase'] + sums['none']
            ret._step({'tax_output': output, 'tax_input': inputs, 'tax_net': output - inputs})
            ret._nc_run_checks()

    def _nc_run_checks(self):
        self.ensure_one()
        Move, Line = self.env['account.move'], self.env['account.move.line']
        period = [('company_id', '=', self.company_id.id),
                  ('date', '>=', self.date_from), ('date', '<=', self.date_to)]
        drafts = Move.search_count(period + [('state', '=', 'draft')])
        untaxed = Move.search_count(period + [
            ('state', '=', 'posted'), ('move_type', 'in', ('out_invoice', 'out_refund', 'in_invoice', 'in_refund')),
            ('invoice_line_ids.tax_ids', '=', False)])
        no_trn = len(Line._read_group(self._nc_tax_domain() + [
            ('move_id.move_type', 'in', ('in_invoice', 'in_refund')), ('partner_id.vat', '=', False)], ['partner_id']))
        unmatched = self.env['account.bank.statement.line'].search_count([
            ('company_id', '=', self.company_id.id), ('date', '>=', self.date_from), ('date', '<=', self.date_to),
            ('is_reconciled', '=', False)])
        earlier = self.search_count([('company_id', '=', self.company_id.id), ('date_to', '<', self.date_from),
                                     ('state', 'in', ('draft', 'reviewed'))])
        checks = [('drafts', drafts, True), ('earlier', earlier, True), ('untaxed', untaxed, False),
                  ('trn', no_trn, False), ('bank', unmatched, False)]
        self.sudo().check_ids = [Command.clear()] + [
            Command.create({'code': code, 'count': count, 'blocking': blocking}) for code, count, blocking in checks]

    # ------------------------------------------------------------ steps
    def _nc_require_manager(self):
        if not self.env.user.has_group('account.group_account_manager'):
            raise AccessError(self.env._("Only an Accounting Administrator submits or reopens a tax return."))

    def action_review(self):
        for ret in self.filtered(lambda r: r.state == 'draft'):
            ret.action_refresh()
            ret._step({'state': 'reviewed'})

    def action_submit(self):
        self._nc_require_manager()
        for ret in self:
            if ret.state != 'reviewed':
                raise UserError(self.env._("Review the return before submitting it."))
            ret.action_refresh()
            stop = ret.check_ids.filtered(lambda c: c.blocking and c.count)
            if stop:
                names = dict(stop._fields['code']._description_selection(self.env))
                raise UserError(self.env._("Solve this first: %s.", ', '.join(
                    f"{names[c.code]} ({c.count})" for c in stop)))
            move = ret._nc_closing_entry()
            ret._step({'state': 'submitted', 'move_id': move.id, 'previous_lock': ret.company_id.tax_lock_date})
            if not ret.company_id.tax_lock_date or ret.company_id.tax_lock_date < ret.date_to:
                ret.company_id.sudo().tax_lock_date = ret.date_to

    def action_pay(self):
        for ret in self:
            if ret.state != 'submitted':
                raise UserError(self.env._("Only a submitted return can be marked as paid."))
            ret._step({'state': 'paid'})

    def action_reopen(self):
        self._nc_require_manager()
        for ret in self:
            if ret.state == 'draft':
                continue
            if self.search_count([('company_id', '=', ret.company_id.id), ('date_from', '>', ret.date_to),
                                  ('state', 'in', ('submitted', 'paid'))], limit=1):
                raise UserError(self.env._("A later return is already submitted. Reopen that one first."))
            if ret.company_id.tax_lock_date == ret.date_to:
                ret.company_id.sudo().tax_lock_date = ret.previous_lock
            move = ret.move_id
            ret._step({'state': 'draft', 'move_id': False})
            move._unlink_or_reverse()

    @api.ondelete(at_uninstall=False)
    def _unlink_only_open(self):
        if any(ret.state in ('submitted', 'paid') for ret in self):
            raise UserError(self.env._("A submitted tax return cannot be deleted."))

    def _nc_closing_entry(self):
        self.ensure_one()
        amounts, nets = defaultdict(float), defaultdict(float)
        for tax, account, balance in self.env['account.move.line']._read_group(
                self._nc_tax_domain(), ['tax_line_id', 'account_id'], ['balance:sum']):
            group = tax.tax_group_id.with_company(self.company_id)
            if group.nc_vat_auto_settle or not balance:
                continue
            if not group.tax_payable_account_id or not group.tax_receivable_account_id:
                raise UserError(self.env._(
                    "The tax group “%s” has no payable or receivable account for the closing entry.", group.name))
            if account in (group.tax_payable_account_id, group.tax_receivable_account_id):
                continue
            amounts[account] -= balance
            nets[group] += balance
        round_ = self.currency_id.round
        lines = [(account, round_(amount)) for account, amount in amounts.items()]
        lines += [(group.tax_receivable_account_id if net > 0 else group.tax_payable_account_id, round_(net))
                  for group, net in nets.items()]
        lines = [(account, amount) for account, amount in lines if amount]
        if not lines:
            return self.env['account.move']
        journal = self.env['account.journal'].search([
            *self.env['account.journal']._check_company_domain(self.company_id), ('type', '=', 'general')], limit=1)
        move = self.env['account.move'].create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': self.date_to, 'ref': self.name,
            'line_ids': [Command.create({
                'name': self.name, 'account_id': account.id, 'debit': max(amount, 0.0), 'credit': max(-amount, 0.0)})
                for account, amount in lines]})
        move._post(soft=False)
        return move

    def action_open_items(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.name, 'res_model': 'account.move.line',
                'view_mode': 'list,pivot', 'domain': self._nc_tax_domain(),
                'context': {'search_default_group_by_account': 1, 'create': False}}

    def action_open_report(self):
        self.ensure_one()
        return {'type': 'ir.actions.client', 'tag': 'ncollection_account_reports.report_viewer',
                'name': self.env._("Tax Analysis"),
                'context': {'nc_report_model': 'ncollection.account.report.tax.analysis',
                            'nc_report_filters': {'date_from': str(self.date_from), 'date_to': str(self.date_to)}}}


class NcTaxReturnCheck(models.Model):
    _name = 'ncollection.tax.return.check'
    _description = 'Tax Return Check'

    return_id = fields.Many2one('ncollection.tax.return', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='return_id.company_id', store=True)
    code = fields.Selection(
        [('drafts', 'Draft entries in the period'), ('earlier', 'Earlier returns not submitted'),
         ('untaxed', 'Invoices and bills with a line that has no tax'),
         ('trn', 'Suppliers with input tax and no tax number'), ('bank', 'Bank transactions not matched')],
        string='Check', required=True)
    count = fields.Integer(string='Found')
    blocking = fields.Boolean(string='Must Be Solved')
    result = fields.Selection([('ok', 'Passed'), ('warning', 'To check'), ('stop', 'To solve')],
                              compute='_compute_result')

    @api.depends('count', 'blocking')
    def _compute_result(self):
        for check in self:
            check.result = 'ok' if not check.count else 'stop' if check.blocking else 'warning'
