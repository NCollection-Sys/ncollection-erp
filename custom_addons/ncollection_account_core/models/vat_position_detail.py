# -*- coding: utf-8 -*-
"""R11 (release twelve): what a VAT Payable / VAT Receivable balance is made of - opened by clicking its amount on
the Balance Sheet, the Summary or the account.

Read-only and built from REAL journal items of that account (nothing computed that the ledger does not hold):
opening balance, every movement of the period classified by its source (output VAT of sales, input VAT of purchases,
adjustments, reversals, payable / receivable split, other entries such as a VAT payment), closing balance; each
movement opens its entry and the settled document. Opening + movements = closing = the figure clicked. What is
still waiting in the Input / Output VAT accounts (before "Settle From", or not part of an automatic group) is shown
apart as "not settled", never mixed into the balance.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError

KINDS = [('output', 'Output VAT'), ('input', 'Input VAT'), ('adjustment', 'Adjustment'),
         ('reversal', 'Reversal'), ('split', 'Payable / Receivable split'), ('other', 'Other entry')]


class NcVatPositionDetail(models.TransientModel):
    _name = 'ncollection.vat.position.detail'
    _description = 'VAT Balance Detail'

    account_id = fields.Many2one('account.account', required=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date_from = fields.Date(string='From')
    date_to = fields.Date(string='To', required=True)
    tax_group_id = fields.Many2one('account.tax.group', readonly=True)
    opening = fields.Monetary(string='Opening Balance', compute='_compute_figures')
    output_vat = fields.Monetary(string='Output VAT', compute='_compute_figures')
    input_vat = fields.Monetary(string='Recoverable Input VAT', compute='_compute_figures')
    adjustments = fields.Monetary(compute='_compute_figures')
    settlements = fields.Monetary(string='Split / Reversals', compute='_compute_figures')
    other = fields.Monetary(string='Other Entries', compute='_compute_figures')
    closing = fields.Monetary(string='Closing Balance', compute='_compute_figures')
    not_settled = fields.Monetary(string='Not Yet Settled (Input / Output VAT)', compute='_compute_figures')
    line_ids = fields.One2many('ncollection.vat.position.line', 'detail_id', readonly=True)

    @api.model
    def _nc_vat_groups_of(self, account, company=None):
        domain = [('nc_vat_auto_settle', '=', True), '|', ('tax_payable_account_id', '=', account.id),
                  ('tax_receivable_account_id', '=', account.id)]
        if company:
            domain = [('company_id', 'parent_of', company.id)] + domain     # never another company's group
        return self.env['account.tax.group'].sudo().search(domain, order='sequence, id')

    @api.model
    def nc_open_for(self, account, company, date_to, date_from=False):
        """The detail action for ``account``, or False when it is not a settlement account (callers fall back)."""
        groups = self._nc_vat_groups_of(account, company)
        if not groups:
            return False
        account.check_access('read')
        if company not in self.env.user.company_ids:
            raise AccessError(self.env._("You are not allowed to report on this company."))
        detail = self.create({'account_id': account.id, 'company_id': company.id, 'date_to': date_to,
                              'date_from': date_from or False, 'tax_group_id': groups[:1].id})
        detail._nc_build_lines()
        return {'type': 'ir.actions.act_window', 'name': self.env._("VAT Balance — %s", account.display_name),
                'res_model': self._name, 'res_id': detail.id, 'view_mode': 'form', 'target': 'current',
                'views': [(self.env.ref('ncollection_account_core.view_nc_vat_position_detail_form').id, 'form')]}

    def _nc_base_domain(self):
        self.ensure_one()
        return [('account_id', '=', self.account_id.id), ('company_id', '=', self.company_id.id),
                ('parent_state', '=', 'posted'), ('date', '<=', self.date_to)]

    @api.model
    def _nc_kind(self, move):
        if not move.nc_vat_settlement_group_id:
            return 'other'
        if move.reversed_entry_id:
            return 'reversal'
        source = move.nc_vat_settlement_source_id
        if not source:
            return 'split'
        if source.move_type in ('out_invoice', 'out_refund', 'out_receipt'):
            return 'output'
        if source.move_type in ('in_invoice', 'in_refund', 'in_receipt'):
            return 'input'
        return 'adjustment'

    @api.model_create_multi
    def create(self, vals_list):
        """Security review (R11): the detail is created by ``nc_open_for`` only, but the ACL lets a reader create it
        over RPC, so the same checks hold here - an account the reader can read, a company the reader works in, a
        settlement account of THAT company - never a detail on someone else's books."""
        for vals in vals_list:
            account = self.env['account.account'].browse(vals.get('account_id')).exists()
            company = self.env['res.company'].browse(vals.get('company_id')).exists()
            if not account or not company or company not in self.env.user.company_ids:
                raise AccessError(self.env._("You are not allowed to report on this company."))
            account.check_access('read')
            groups = self._nc_vat_groups_of(account, company)
            if not groups:
                raise AccessError(self.env._("This account is not a VAT settlement account of this company."))
            if vals.get('tax_group_id') not in groups.ids:   # never a group of another company: derived here
                vals['tax_group_id'] = groups[:1].id
        return super().create(vals_list)

    def _nc_build_lines(self):
        self.ensure_one()
        domain = self._nc_base_domain()
        if self.date_from:
            domain.append(('date', '>=', self.date_from))
        # searched AS THE USER (record rules on journal items apply); only the transient copy is written as sudo,
        # because readers get no write right on the detail lines (security review)
        lines = self.env['account.move.line'].search(domain, order='date, move_id, id')
        self.sudo().line_ids = [(0, 0, {
            'move_line_id': line.id, 'move_id': line.move_id.id, 'date': line.date,
            'journal_id': line.journal_id.id, 'kind': self._nc_kind(line.move_id),
            'source_id': line.move_id.nc_vat_settlement_source_id.id or False,
            'debit': line.debit, 'credit': line.credit, 'balance': line.balance,
        }) for line in lines]

    @api.depends('line_ids', 'date_from', 'date_to', 'account_id')
    def _compute_figures(self):
        MoveLine = self.env['account.move.line']
        for detail in self:
            opening = 0.0
            if detail.date_from:
                opening = MoveLine._read_group(detail._nc_base_domain() + [('date', '<', detail.date_from)],
                                               [], ['balance:sum'])[0][0] or 0.0
            sums = {key: 0.0 for key, _label in KINDS}
            for line in detail.line_ids:
                sums[line.kind] += line.balance
            detail.opening = opening
            detail.output_vat = sums['output']
            detail.input_vat = sums['input']
            detail.adjustments = sums['adjustment']
            detail.settlements = sums['split'] + sums['reversal']
            detail.other = sums['other']
            detail.closing = opening + sum(sums.values())
            group = detail.tax_group_id
            pending = 0.0
            if group:
                pending = MoveLine._read_group([
                    ('account_id', 'in', group._nc_vat_tax_accounts().ids), ('company_id', '=', detail.company_id.id),
                    ('parent_state', '=', 'posted'), ('date', '<=', detail.date_to)], [], ['balance:sum'])[0][0] or 0.0
            detail.not_settled = pending


class NcVatPositionLine(models.TransientModel):
    _name = 'ncollection.vat.position.line'
    _description = 'VAT Balance Detail Line'
    _order = 'date, id'

    detail_id = fields.Many2one('ncollection.vat.position.detail', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='detail_id.currency_id')
    move_line_id = fields.Many2one('account.move.line', readonly=True)
    move_id = fields.Many2one('account.move', string='Entry', readonly=True)
    date = fields.Date(readonly=True)
    journal_id = fields.Many2one('account.journal', readonly=True)
    kind = fields.Selection(KINDS, string='Movement', readonly=True)
    source_id = fields.Many2one('account.move', string='Document', readonly=True)
    debit = fields.Monetary(readonly=True)
    credit = fields.Monetary(readonly=True)
    balance = fields.Monetary(string='Net', readonly=True)
    state = fields.Selection(related='move_id.state', string='Status')

    def action_open_entry(self):
        self.ensure_one()
        self.move_id.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'res_id': self.move_id.id,
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'current'}


class AccountAccountVatDetail(models.Model):
    _inherit = 'account.account'

    nc_is_vat_settlement_account = fields.Boolean(compute='_compute_nc_is_vat_settlement_account')

    def _compute_nc_is_vat_settlement_account(self):
        Detail = self.env['ncollection.vat.position.detail']
        for account in self:
            account.nc_is_vat_settlement_account = bool(account.id and Detail._nc_vat_groups_of(account))

    def action_nc_vat_detail(self):
        self.ensure_one()
        return self.env['ncollection.vat.position.detail'].nc_open_for(
            self, self.env.company, fields.Date.context_today(self))
