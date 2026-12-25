# -*- coding: utf-8 -*-
"""The accounting policy of one company: which accounts, which recognition method, from which date.

Nothing sensitive is posted without an APPROVED policy, and nothing here is guessed from the chart of accounts: an
accountant maps it and somebody else approves it. A change is a new policy with its own effective date; the documents
already posted keep the entries they have. This module applies the mapping. It does not assert that the mapping meets
IFRS 15, a tax law or a local standard.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

METHODS = [('invoice', 'When invoiced'), ('output', 'Over time: certified value'),
           ('accepted', 'Over time: accepted work'), ('cost', 'Over time: cost to cost'),
           ('manual', 'Over time: approved percentage')]


class ConstructionPolicy(models.Model):
    _name = 'ncollection.construction.policy'
    _inherit = ['ncollection.construction.workflow']
    _description = 'Construction accounting policy'
    _order = 'company_id, effective_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True, default=lambda self: self.env._('Accounting policy'))
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    effective_date = fields.Date(required=True, default=fields.Date.context_today)
    recognition_method = fields.Selection(METHODS, required=True, default='invoice', tracking=True)
    note = fields.Text(string='Basis and assessment', help="Who assessed the contracts, and on what basis.")

    revenue_account_id = fields.Many2one('account.account', string='Contract revenue', check_company=True)
    contract_asset_account_id = fields.Many2one('account.account', string='Contract asset', check_company=True)
    contract_liability_account_id = fields.Many2one(
        'account.account', string='Contract liability', check_company=True,
        help="Progress billing goes here when revenue is recognised over time.")
    retention_receivable_account_id = fields.Many2one(
        'account.account', string='Retention held by customers', check_company=True)
    advance_received_account_id = fields.Many2one(
        'account.account', string='Advances from customers', check_company=True)
    subcontract_account_id = fields.Many2one('account.account', string='Subcontract cost', check_company=True)
    retention_payable_account_id = fields.Many2one(
        'account.account', string='Retention kept from subcontractors', check_company=True)
    advance_paid_account_id = fields.Many2one(
        'account.account', string='Advances to subcontractors', check_company=True)
    deduction_income_account_id = fields.Many2one(
        'account.account', string='Deductions from subcontractors', check_company=True)
    deduction_expense_account_id = fields.Many2one(
        'account.account', string='Deductions by customers', check_company=True)
    custody_account_id = fields.Many2one(
        'account.account', string='Site custody', check_company=True,
        domain=[('account_type', '=', 'asset_receivable')],
        help="A receivable account, so what a holder owes is reconciled and aged like any other balance.")
    site_cost_account_id = fields.Many2one('account.account', string='Site cost (default)', check_company=True)
    material_cost_account_id = fields.Many2one('account.account', string='Materials used', check_company=True)
    journal_id = fields.Many2one('account.journal', string='Construction entries journal', check_company=True,
                                 domain=[('type', '=', 'general')])
    advance_taxable = fields.Boolean(string='Tax the advance invoice',
                                     help="Follow the tax rule of the company's country, confirmed by its accountant.")

    def _approval_project(self):
        return self.env['project.project']

    @api.constrains('custody_account_id', 'retention_receivable_account_id', 'advance_received_account_id',
                    'retention_payable_account_id', 'advance_paid_account_id', 'contract_asset_account_id',
                    'contract_liability_account_id', 'state')
    def _check_accounts(self):
        for policy in self:
            if policy.custody_account_id and policy.custody_account_id.account_type != 'asset_receivable':
                raise ValidationError(self.env._("The site custody account must be a receivable account."))
            held = (policy.retention_receivable_account_id | policy.advance_received_account_id
                    | policy.retention_payable_account_id | policy.advance_paid_account_id
                    | policy.contract_asset_account_id | policy.contract_liability_account_id)
            if any(a.account_type in ('asset_receivable', 'liability_payable', 'income', 'expense') for a in held):
                raise ValidationError(self.env._(
                    "Retention, advance and contract balances need balance sheet accounts that are neither the "
                    "receivable nor the payable account."))
            names = [n for n in policy._fields if n.endswith('_account_id') and policy[n] and n not in (
                'revenue_account_id', 'subcontract_account_id', 'deduction_income_account_id',
                'deduction_expense_account_id', 'site_cost_account_id', 'material_cost_account_id')]
            if len({policy[n].id for n in names}) != len(names):
                raise ValidationError(self.env._("Each construction balance needs an account of its own."))

    def _check_ready(self):
        self.ensure_one()
        needed = ['revenue_account_id', 'retention_receivable_account_id', 'advance_received_account_id',
                  'subcontract_account_id', 'retention_payable_account_id', 'advance_paid_account_id',
                  'custody_account_id', 'site_cost_account_id', 'journal_id']
        if self.recognition_method != 'invoice':
            needed += ['contract_asset_account_id', 'contract_liability_account_id']
        missing = [self._fields[n]._description_string(self.env) for n in needed if not self[n]]
        if missing:
            raise UserError(self.env._("Choose these first: %s", ', '.join(missing)))

    def _before_approved(self):
        if self.search_count([('company_id', '=', self.company_id.id), ('state', '=', 'approved'),
                              ('effective_date', '=', self.effective_date)], limit=1):
            raise UserError(self.env._("An approved policy already starts on that date."))
        others = self.search([('company_id', '=', self.company_id.id), ('state', '=', 'approved')])
        for name in ('contract_asset_account_id', 'contract_liability_account_id'):
            old = others[name] - self[name] if self[name] else self[name]
            if old and self.env['account.move.line'].search_count(
                    [('account_id', 'in', old.ids), ('company_id', '=', self.company_id.id),
                     ('parent_state', '!=', 'cancel')], limit=1):
                raise UserError(self.env._(
                    "%s keeps its account: revenue recognised over time already has a balance there.",
                    self._fields[name]._description_string(self.env)))

    @api.model
    def _for(self, company, date=None, *needs):
        """The approved policy in force, with the accounts the caller needs. Never a default."""
        policy = self.sudo().search([('company_id', '=', company.id), ('state', '=', 'approved'),
                                     ('effective_date', '<=', date or fields.Date.context_today(self))],
                                    order='effective_date desc', limit=1)
        if not policy:
            raise UserError(self.env._(
                "%s has no approved construction accounting policy for this date. An accountant prepares it under "
                "Construction > Configuration.", company.name))
        missing = [policy._fields[n]._description_string(self.env) for n in needs if not policy[n]]
        if missing:
            raise UserError(self.env._("The accounting policy is missing: %s", ', '.join(missing)))
        return policy
