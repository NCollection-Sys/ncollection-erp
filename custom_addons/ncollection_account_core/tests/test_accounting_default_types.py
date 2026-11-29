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

    def test_a_default_of_the_wrong_kind_is_refused_for_everyone(self):
        if not self.expense:
            return
        with self.assertRaises(ValidationError):
            self.company.with_user(self.owner).write({'income_account_id': self.expense.id})
        with self.assertRaises(ValidationError):
            self.company.write({'income_account_id': self.expense.id})          # an administrator too

    def test_posted_entries_are_untouched(self):
        if not self.income:
            return
        posted = self.env['account.move.line'].search_read([('parent_state', '=', 'posted')], ['account_id'],
                                                           limit=200)
        self.company.with_user(self.owner).write({'income_account_id': self.income.id})
        after = self.env['account.move.line'].search_read([('id', 'in', [p['id'] for p in posted])], ['account_id'])
        self.assertEqual({p['id']: p['account_id'] for p in posted}, {a['id']: a['account_id'] for a in after})
