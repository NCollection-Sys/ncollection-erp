# -*- coding: utf-8 -*-
"""Financial Appearance: per company, presentation only, safe colours, the right people edit it."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models.financial_appearance import DEFAULTS


@tagged('post_install', '-at_install')
class TestFinancialAppearance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        common = {'company_id': company.id, 'company_ids': [(6, 0, company.ids)]}
        cls.owner = new_test_user(cls.env, login='fa_owner',
                                  groups='base.group_user,ncollection_core.group_role_owner', **common)
        cls.manager = new_test_user(cls.env, login='fa_manager',
                                    groups='base.group_user,account.group_account_manager', **common)
        cls.clerk = new_test_user(cls.env, login='fa_clerk', groups='base.group_user,account.group_account_invoice',
                                  **common)
        cls.Appearance = cls.env['ncollection.fin.appearance']

    def test_the_owner_and_an_accounting_manager_change_it_a_clerk_only_reads_it(self):
        record = self.Appearance._nc_for_company()
        record.with_user(self.owner).write({'use_custom': True, 'debit_color': '#123456', 'zero_display': 'dash'})
        record.with_user(self.manager).write({'row_tint': True})
        self.assertEqual((record.debit_color, record.zero_display, record.row_tint), ('#123456', 'dash', True))
        self.assertTrue(record.with_user(self.clerk).read(['zero_display']))
        with self.assertRaises(AccessError):
            record.with_user(self.clerk).write({'zero_display': 'number'})

    def test_only_readable_hex_colours_are_accepted(self):
        record = self.Appearance._nc_for_company()
        for bad in ('red', '#12345', 'url(x)', '#ffffff', '#ffff00', '#123456;color:red'):
            with self.assertRaises(ValidationError, msg=bad):
                record.write({'debit_color': bad})

    def test_reset_restores_the_defaults(self):
        record = self.Appearance._nc_for_company()
        record.write({'use_custom': True, 'credit_color': '#222222', 'zero_display': 'dash', 'row_tint': True})
        record.action_reset_defaults()
        self.assertEqual(record.credit_color, DEFAULTS['credit_color'])
        self.assertEqual((record.zero_display, record.row_tint), ('number', False))

    def test_each_company_has_its_own_and_cannot_read_another(self):
        other = self.env['res.company'].create({'name': 'FA Other'})
        mine = self.Appearance._nc_for_company()
        theirs = self.Appearance._nc_for_company(other)
        self.assertNotEqual(mine, theirs)
        visible = self.Appearance.with_user(self.manager).search([])
        self.assertIn(mine, visible)
        self.assertNotIn(theirs, visible)

    def test_the_session_carries_the_preferences_and_nothing_stored_changes(self):
        record = self.Appearance._nc_for_company()
        record.write({'use_custom': True, 'zero_display': 'dash', 'in_color': '#1e6b45'})
        value = record._nc_session_value()
        self.assertEqual((value['zero'], value['in_color']), ('dash', '#1e6b45'))
        lines = self.env['account.move.line'].search_read([('balance', '=', 0)], ['balance'], limit=20)
        self.assertTrue(all(line['balance'] == 0 for line in lines))        # zero stays a number
