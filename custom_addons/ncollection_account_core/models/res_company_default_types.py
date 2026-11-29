# -*- coding: utf-8 -*-
"""Accounting Defaults: the KIND of account each default may be, enforced at the ORM for every writer.

The form's domains are only a hint; a wrong kind of default account (an expense account as the income default, an
outstanding-receipts account as the transfer account) would only fail later, at posting or reconciliation, or post
silently to the wrong side. Only the field being written is checked, so an existing database that already holds an
unusual value is not blocked until someone changes that very default.
"""
from odoo import api, models
from odoo.exceptions import ValidationError

ACCOUNT_TYPES = {
    'income_account_id': ('income', 'income_other'),
    'expense_account_id': ('expense', 'expense_other', 'expense_direct_cost', 'expense_depreciation'),
    'transfer_account_id': ('asset_current',),
    'account_journal_suspense_account_id': ('asset_current', 'liability_current'),
    'default_cash_difference_income_account_id': ('income', 'income_other'),
    'default_cash_difference_expense_account_id': ('expense', 'expense_other'),
    'income_currency_exchange_account_id': ('income', 'income_other'),
    'expense_currency_exchange_account_id': ('expense', 'expense_other'),
    'account_journal_early_pay_discount_gain_account_id': ('income', 'income_other'),
    'account_journal_early_pay_discount_loss_account_id': ('expense', 'expense_other'),
    'revenue_accrual_account_id': ('asset_current', 'liability_current'),
    'expense_accrual_account_id': ('asset_current', 'liability_current'),
}
JOURNAL_TYPES = {
    'currency_exchange_journal_id': ('general',),
    'automatic_entry_default_journal_id': ('general',),
}


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model
    def _nc_default_type_fields(self):
        return {name for name in (*ACCOUNT_TYPES, *JOURNAL_TYPES) if name in self._fields}

    def write(self, vals):
        result = super().write(vals)
        for name in set(vals) & self._nc_default_type_fields():
            self._nc_check_default_kind(name)
        return result

    def _nc_check_default_kind(self, name):
        for company in self:
            record = company[name]
            if not record:
                continue
            if name in ACCOUNT_TYPES:
                # a branch uses its parent's accounts (Odoo shares them down the company tree)
                ok = record.account_type in ACCOUNT_TYPES[name] and bool(company.parent_ids & record.company_ids)
            else:
                ok = record.type in JOURNAL_TYPES[name] and record.company_id in company.parent_ids
            if not ok:
                raise ValidationError(self.env._(
                    "%(record)s cannot be the %(field)s of %(company)s: choose an account or journal of the right "
                    "kind that belongs to this company.",
                    record=record.display_name, field=self._fields[name].string, company=company.name))
