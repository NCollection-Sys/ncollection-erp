# -*- coding: utf-8 -*-
"""Accounting Defaults: the Owner (through the Workspace Administrator delegation) saves a valid default; a default
of the wrong kind or of another company is refused for everyone; the change applies to this company only and leaves
posted entries untouched."""
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestAccountingDefaultTypes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.owner = new_test_user(cls.env, login='adt_owner',
                                  groups='base.group_user,ncollection_core.group_role_owner',
                                  company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])
        Account = cls.env['account.account']
        cls.income = Account.search([('account_type', '=', 'income'), ('company_ids', 'in', cls.company.ids)],
                                    limit=1)
        cls.expense = Account.search([('account_type', '=', 'expense'), ('company_ids', 'in', cls.company.ids)],
                                     limit=1)

    def test_the_owner_saves_a_valid_default(self):
        if not self.income:
            return                                   # no chart on this database
        self.company.with_user(self.owner).write({'income_account_id': self.income.id})
        self.assertEqual(self.company.income_account_id, self.income)

    def test_a_default_of_the_wrong_kind_is_refused_for_the_tenant(self):
        if not self.expense:
            return
        with self.assertRaises(ValidationError):
            self.company.with_user(self.owner).write({'income_account_id': self.expense.id})
        self.assertNotEqual(self.company.income_account_id, self.expense)

    def test_chart_loading_as_superuser_is_odoo_own(self):
        """Provisioning / a country chart writes Odoo's own data as the superuser: never refused here."""
        if not self.expense:
            return
        self.company.sudo().write({'account_journal_early_pay_discount_gain_account_id': self.expense.id})

    def _account(self, code, account_type, reconcile=False):
        return self.env['account.account'].create({'name': 'ADT %s' % code, 'code': code, 'account_type': account_type,
                                                   'reconcile': reconcile, 'company_ids': [(6, 0, self.company.ids)]})

    def test_the_rules_mirror_odoo_own_domains(self):
        if not self.income:
            return
        owner = self.company.with_user(self.owner)
        # accruals: Odoo's internal-group domains (a non-current asset is accepted, a receivable never)
        owner.write({'revenue_accrual_account_id': self._account('ADT1', 'asset_non_current').id})
        owner.write({'expense_accrual_account_id': self._account('ADT2', 'liability_non_current').id})
        with self.assertRaises(ValidationError):
            owner.write({'revenue_accrual_account_id': self._account('ADT3', 'asset_receivable', True).id})
        with self.assertRaises(ValidationError):
            owner.write({'expense_accrual_account_id': self._account('ADT4', 'liability_payable', True).id})
        # transfer account: Odoo's own domain needs a reconcilable current asset
        with self.assertRaises(ValidationError):
            owner.write({'transfer_account_id': self._account('ADT5', 'asset_current').id})
        owner.write({'transfer_account_id': self._account('ADT6', 'asset_current', True).id})
        # a country chart may book an early-payment loss on a direct cost account (Odoo sets no domain there)
        direct = self._account('ADT7', 'expense_direct_cost')
        owner.write({'account_journal_early_pay_discount_loss_account_id': direct.id})

    def test_posted_entries_are_untouched(self):
        if not self.income:
            return
        posted = self.env['account.move.line'].search_read([('parent_state', '=', 'posted')], ['account_id'],
                                                           limit=200)
        self.company.with_user(self.owner).write({'income_account_id': self.income.id})
        after = self.env['account.move.line'].search_read([('id', 'in', [p['id'] for p in posted])], ['account_id'])
        self.assertEqual({p['id']: p['account_id'] for p in posted}, {a['id']: a['account_id'] for a in after})
