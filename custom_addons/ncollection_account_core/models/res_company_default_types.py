# -*- coding: utf-8 -*-
"""Accounting Defaults: the KIND of account each default may be, enforced at the ORM for the tenant's own writers.

The form's domains are only a hint; a wrong kind of default account (an expense account as the income default, an
outstanding-receipts account as the transfer account) would only fail later, at posting or reconciliation, or post
silently to the wrong side. Only the field being written is checked, so an existing database that already holds an
unusual value is not blocked until someone changes that very default.

The rules are ODOO'S OWN where Odoo states one (the field domains on res.company: transfer, exchange, accruals) and
the account's internal group elsewhere (income / expense / balance-sheet), never narrower: a country chart may book an
early-payment or exchange loss on any expense type. The check binds the tenant's users (the Owner, a delegate, RPC).
It does not bind the superuser or a platform technical administrator (``base.group_system``): chart-of-accounts
loading and provisioning write these defaults as such, from Odoo's own country data, exactly as in Odoo.
"""
from odoo import api, models
from odoo.exceptions import ValidationError

RECEIVABLE_PAYABLE = ('asset_receivable', 'liability_payable')
EXPENSE_TYPES = ('expense', 'expense_other', 'expense_direct_cost', 'expense_depreciation')

# field: (internal groups allowed, account types allowed or None = any of those groups, excluded types, reconcile)
ACCOUNT_RULES = {
    'income_account_id': (('income',), None, (), False),
    'expense_account_id': (('expense',), EXPENSE_TYPES, (), False),
    # Odoo: [('reconcile', '=', True), ('account_type', '=', 'asset_current')]
    'transfer_account_id': (('asset',), ('asset_current',), (), True),
    'account_journal_suspense_account_id': (('asset', 'liability'), ('asset_current', 'liability_current'), (), False),
    'default_cash_difference_income_account_id': (('income',), None, (), False),
    'default_cash_difference_expense_account_id': (('expense',), None, (), False),
    # Odoo: [('internal_group', '=', 'income')] / [('account_type', 'in', ('expense', 'expense_other'))]
    'income_currency_exchange_account_id': (('income',), None, (), False),
    'expense_currency_exchange_account_id': (('expense',), ('expense', 'expense_other'), (), False),
    'account_journal_early_pay_discount_gain_account_id': (('income',), None, (), False),
    'account_journal_early_pay_discount_loss_account_id': (('expense',), None, (), False),
    # Odoo: internal group asset / liability, never receivable / payable
    'revenue_accrual_account_id': (('asset',), None, RECEIVABLE_PAYABLE, False),
    'expense_accrual_account_id': (('liability',), None, RECEIVABLE_PAYABLE, False),
}
JOURNAL_TYPES = {
    'currency_exchange_journal_id': ('general',),
    'automatic_entry_default_journal_id': ('general',),
}


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model
    def _nc_default_type_fields(self):
        return {name for name in (*ACCOUNT_RULES, *JOURNAL_TYPES) if name in self._fields}

    def write(self, vals):
        result = super().write(vals)
        if not self.env.su and not self.env.user.has_group('base.group_system'):
            for name in set(vals) & self._nc_default_type_fields():
                self._nc_check_default_kind(name)
        return result

    def _nc_check_default_kind(self, name):
        for company in self:
            record = company[name].sudo()       # read for the check only (the writer's own access was checked)
            if not record:
                continue
            if name in ACCOUNT_RULES:
                groups, types, excluded, reconcile = ACCOUNT_RULES[name]
                # a branch uses its parent's accounts (Odoo shares them down the company tree)
                ok = (record.internal_group in groups and (not types or record.account_type in types)
                      and record.account_type not in excluded and (record.reconcile or not reconcile)
                      and bool(company.parent_ids & record.company_ids))
            else:
                ok = record.type in JOURNAL_TYPES[name] and record.company_id in company.parent_ids
            if not ok:
                raise ValidationError(self.env._(
                    "%(record)s cannot be the %(field)s of %(company)s: choose an account or journal of the right "
                    "kind that belongs to this company.",
                    record=record.display_name, field=self._fields[name].string, company=company.name))
