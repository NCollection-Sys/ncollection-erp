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


@tagged('post_install', '-at_install')
class TestAccountGroupSubtotals(AccountTestInvoicingCommon):
    """R15 (release twelve): every group shows its subtotal - nested two levels deep - in the Balance Sheet AND in
    the Summary, both from the ledger; dates, posting and moving an account change the right subtotals only."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Account = cls.env['account.account']
        cls.bank = Account.create({'name': 'Sub Bank', 'code': 'SUB101', 'account_type': 'asset_cash'})
        cls.cash = Account.create({'name': 'Sub Cash', 'code': 'SUB102', 'account_type': 'asset_cash'})
        cls.customers = Account.create({'name': 'Sub Customers', 'code': 'SUB120', 'account_type': 'asset_current'})
        cls.capital = Account.create({'name': 'Sub Capital', 'code': 'SUB300', 'account_type': 'equity'})
        Group = cls.env['ncollection.account.group']
        cls.main = Group.create({'name': 'Sub Current Assets', 'sequence': 1})
        cls.liquid = Group.create({'name': 'Sub Cash & Banks', 'parent_id': cls.main.id, 'sequence': 1})
        cls.receivables = Group.create({'name': 'Sub Receivables', 'parent_id': cls.main.id, 'sequence': 2})
        (cls.bank | cls.cash).nc_group_id = cls.liquid
        cls.customers.nc_group_id = cls.receivables
        cls._post(cls.bank, 10000.0, date(2026, 2, 1))
        cls._post(cls.cash, 2000.0, date(2026, 2, 1))
        cls._post(cls.customers, 8000.0, date(2026, 5, 1))

    @classmethod
    def _post(cls, account, amount, day):
        move = cls.env['account.move'].create({
            'move_type': 'entry', 'journal_id': cls.company_data['default_journal_misc'].id, 'date': day,
            'line_ids': [(0, 0, {'account_id': account.id, 'debit': amount, 'credit': 0.0}),
                         (0, 0, {'account_id': cls.capital.id, 'debit': 0.0, 'credit': amount})]})
        move.action_post()

    def _bs(self, date_to=date(2026, 12, 31)):
        wizard = self.env['ncollection.account.report.balance.sheet'].create({
            'date_from': date(2026, 1, 1), 'date_to': date_to, 'target_move': 'posted', 'comparison_type': 'none'})
        rows = wizard._nc_compute_lines()
        return wizard, rows, {r['label']: r for r in rows if (r.get('key') or '').startswith('group_')}

    def test_balance_sheet_parent_and_subgroup_subtotals(self):
        wizard, rows, groups = self._bs()
        self.assertAlmostEqual(groups['Sub Current Assets']['current_amount'], 20000.0)
        self.assertAlmostEqual(groups['Sub Cash & Banks']['current_amount'], 12000.0)
        self.assertAlmostEqual(groups['Sub Receivables']['current_amount'], 8000.0)
        main_level = groups['Sub Current Assets']['level']
        self.assertEqual(groups['Sub Cash & Banks']['level'], main_level + 1, 'subgroups one level deeper')
        self.assertEqual(groups['Sub Receivables']['level'], main_level + 1)
        bank_row = next(r for r in rows if r.get('account_id') == self.bank.id)
        self.assertEqual(bank_row['level'], main_level + 2, 'accounts beneath their subgroup')
        # parent = sum of children, children = sum of their accounts (ledger figures, each account once)
        accounts = {r['account_id']: r['current_amount'] for r in rows if r.get('account_id')}
        self.assertAlmostEqual(groups['Sub Cash & Banks']['current_amount'],
                               accounts[self.bank.id] + accounts[self.cash.id])
        self.assertAlmostEqual(groups['Sub Current Assets']['current_amount'],
                               groups['Sub Cash & Banks']['current_amount']
                               + groups['Sub Receivables']['current_amount'])
        self.assertEqual(len([r for r in rows if r.get('account_id') == self.bank.id]), 1)
        assets, liabilities_equity = wizard._nc_totals()
        self.assertAlmostEqual(assets, liabilities_equity, msg='Assets = Liabilities + Equity')

    def test_date_filter_recalculates_subtotals(self):
        _wizard, _rows, groups = self._bs(date_to=date(2026, 3, 31))
        self.assertAlmostEqual(groups['Sub Current Assets']['current_amount'], 12000.0)
        self.assertAlmostEqual(groups['Sub Cash & Banks']['current_amount'], 12000.0)
        self.assertNotIn('Sub Receivables', groups, 'no balance yet at that date: no empty heading')

    def test_new_posting_and_moving_an_account_update_the_right_subtotals(self):
        wizard, _rows, _groups = self._bs()
        totals_before = wizard._nc_totals()
        self._post(self.customers, 500.0, date(2026, 6, 1))
        _w, _r, groups = self._bs()
        self.assertAlmostEqual(groups['Sub Receivables']['current_amount'], 8500.0)
        self.assertAlmostEqual(groups['Sub Current Assets']['current_amount'], 20500.0)
        self.cash.nc_group_id = self.receivables
        wizard2, _r, groups = self._bs()
        self.assertAlmostEqual(groups['Sub Cash & Banks']['current_amount'], 10000.0)
        self.assertAlmostEqual(groups['Sub Receivables']['current_amount'], 10500.0)
        self.assertAlmostEqual(groups['Sub Current Assets']['current_amount'], 20500.0, msg='parent unchanged')
        self.assertAlmostEqual(wizard2._nc_totals()[0], totals_before[0] + 500.0)

    def test_summary_shows_the_same_groups_with_their_subtotals(self):
        dashboard = self.env['ncollection.dashboard.data'].with_context(
            nc_summary_from=date(2026, 1, 1), nc_summary_to=date(2026, 12, 31))
        summary = dashboard._compute_balance_sheet_summary()
        groups = {r['label']: r for r in summary['rows'] if r['key'].startswith('group_')}
        _wizard, _rows, bs_groups = self._bs()
        for label in ('Sub Current Assets', 'Sub Cash & Banks', 'Sub Receivables'):
            self.assertIn(label, groups, 'a group in the Summary')
            self.assertAlmostEqual(groups[label]['value'], bs_groups[label]['current_amount'],
                                   msg='%s: the Summary subtotal is the Balance Sheet subtotal' % label)
            self.assertEqual(groups[label]['level'], bs_groups[label]['level'], 'same nesting')
        self.assertEqual(groups['Sub Cash & Banks']['level'], groups['Sub Current Assets']['level'] + 1)
        self.assertEqual(set(groups['Sub Cash & Banks']['account_ids']), {self.bank.id, self.cash.id},
                         'a group subtotal opens exactly its accounts')
