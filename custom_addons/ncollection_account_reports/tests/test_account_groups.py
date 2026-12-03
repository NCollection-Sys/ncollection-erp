# -*- coding: utf-8 -*-
"""R05 (release twelve): explicit Account Groups in the Balance Sheet (and the Summary, which reads its rows) -
groups nest, subtotal, never double count, and moving an account between groups changes no balance."""
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install')
class TestAccountGroups(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Account = cls.env['account.account']
        cls.cash = Account.create({'name': 'Grp Cash', 'code': 'GRP100', 'account_type': 'asset_current'})
        cls.bank = Account.create({'name': 'Grp Bank', 'code': 'GRP101', 'account_type': 'asset_current'})
        cls.loose = Account.create({'name': 'Grp Loose', 'code': 'GRP102', 'account_type': 'asset_current'})
        cls.equity = Account.create({'name': 'Grp Capital', 'code': 'GRP300', 'account_type': 'equity'})
        journal = cls.company_data['default_journal_misc']
        for account, amount in ((cls.cash, 100.0), (cls.bank, 250.0), (cls.loose, 40.0)):
            move = cls.env['account.move'].create({
                'move_type': 'entry', 'journal_id': journal.id, 'date': date(2026, 3, 1), 'line_ids': [
                    (0, 0, {'account_id': account.id, 'debit': amount, 'credit': 0.0}),
                    (0, 0, {'account_id': cls.equity.id, 'debit': 0.0, 'credit': amount})]})
            move.action_post()
        Group = cls.env['ncollection.account.group']
        cls.assets = Group.create({'name': 'My Assets', 'sequence': 1})
        cls.liquid = Group.create({'name': 'Liquid', 'parent_id': cls.assets.id, 'sequence': 1})
        cls.cash.nc_group_id = cls.liquid
        cls.bank.nc_group_id = cls.liquid

    def _rows(self):
        wizard = self.env['ncollection.account.report.balance.sheet'].create({
            'date_from': date(2026, 1, 1), 'date_to': date(2026, 12, 31), 'target_move': 'posted',
            'comparison_type': 'none'})
        return wizard, wizard._nc_compute_lines()

    def test_hierarchy_subtotals_and_no_double_counting(self):
        wizard, rows = self._rows()
        by_label = {row['label']: row for row in rows}
        self.assertEqual(by_label['My Assets']['level'], 2)
        self.assertEqual(by_label['Liquid']['level'], 3)
        self.assertAlmostEqual(by_label['My Assets']['current_amount'], 350.0)
        self.assertAlmostEqual(by_label['Liquid']['current_amount'], 350.0)
        cash_row = next(r for r in rows if r['account_id'] == self.cash.id)
        self.assertEqual(cash_row['level'], 4)
        self.assertEqual(len([r for r in rows if r['account_id'] == self.cash.id]), 1, 'one row per account')
        loose_row = next(r for r in rows if r['account_id'] == self.loose.id)
        self.assertEqual(loose_row['level'], 2, 'an ungrouped account stays where it was')
        current = next(r for r in rows if r['key'] == 'current_assets')
        detail = sum(r['current_amount'] for r in rows
                     if r['account_id'] and r['key'] is False and r is not current and r['level'] >= 2
                     and r['account_id'] in (self.cash.id, self.bank.id, self.loose.id))
        self.assertAlmostEqual(detail, 390.0)
        assets_total, liabilities_equity = wizard._nc_totals()
        self.assertAlmostEqual(assets_total, liabilities_equity)

    def test_moving_an_account_changes_no_balance(self):
        wizard, before = self._rows()
        totals_before = wizard._nc_totals()
        balance_before = self.cash.current_balance
        lines_before = self.env['account.move.line'].search_count([('account_id', '=', self.cash.id)])
        other = self.env['ncollection.account.group'].create({'name': 'Other', 'parent_id': self.assets.id})
        self.cash.nc_group_id = other
        wizard2, after = self._rows()
        self.assertEqual(wizard2._nc_totals(), totals_before)
        self.cash.invalidate_recordset()
        self.assertAlmostEqual(self.cash.current_balance, balance_before)
        self.assertEqual(self.env['account.move.line'].search_count([('account_id', '=', self.cash.id)]),
                         lines_before)
        by_label = {row['label']: row for row in after}
        self.assertAlmostEqual(by_label['Liquid']['current_amount'], 250.0)
        self.assertAlmostEqual(by_label['Other']['current_amount'], 100.0)
        self.assertAlmostEqual(by_label['My Assets']['current_amount'], 350.0)

    def test_no_cycle_and_no_delete_with_accounts(self):
        with self.assertRaises(UserError, msg="cycle refused (parent_store or our constraint)"):
            self.assets.parent_id = self.liquid
        with self.assertRaises(UserError):
            self.liquid.unlink()

    def test_empty_group_is_not_shown(self):
        self.env['ncollection.account.group'].create({'name': 'Empty Group'})
        _wizard, rows = self._rows()
        self.assertNotIn('Empty Group', [r['label'] for r in rows])
