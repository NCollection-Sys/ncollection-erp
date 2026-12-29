# -*- coding: utf-8 -*-
"""The presentation layer over the engine rows: headings with totals, account classes, several periods, cash basis,
the amounts' unit, notes. The accounting itself is tested where it is computed."""
from datetime import date

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged


@tagged('post_install', '-at_install')
class TestReportLayout(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Service = cls.env['ncollection.report.service']
        cls.PL = cls.env['ncollection.account.report.profit.loss']
        cls.revenue = cls.company_data['default_account_revenue']
        cls.expense = cls.company_data['default_account_expense']
        cls.receivable = cls.company_data['default_account_receivable']
        for year, amount in ((2022, 100.0), (2023, 200.0), (2024, 300.0), (2025, 400.0)):
            cls._entry(date(year, 5, 5), amount)

    @classmethod
    def _entry(cls, day, amount, debit=None, credit=None, post=True):
        move = cls.env['account.move'].create({
            'move_type': 'entry', 'date': day, 'journal_id': cls.company_data['default_journal_misc'].id,
            'line_ids': [(0, 0, {'account_id': (debit or cls.receivable).id, 'debit': amount}),
                         (0, 0, {'account_id': (credit or cls.revenue).id, 'credit': amount})]})
        if post:
            move.action_post()
        return move

    def _pl(self, **kw):
        return self.PL.create(dict({'date_from': date(2025, 1, 1), 'date_to': date(2025, 12, 31),
                                    'comparison_type': 'none'}, **kw))

    def _rows(self, wizard):
        return wizard._nc_display_lines(wizard._nc_compute_lines())

    # ---- headings and totals
    def test_a_heading_shows_its_sections_total_never_an_invented_zero(self):
        rows = {r['key']: r for r in self._rows(self._pl()) if r.get('key')}
        self.assertEqual(rows['section_income']['style'], 'section')
        self.assertAlmostEqual(rows['section_income']['current_amount'], 400.0)
        self.assertEqual(rows['net_profit']['style'], 'grand')

    def test_the_trial_balance_is_grouped_and_balances(self):
        self._entry(date(2025, 6, 1), 50.0, debit=self.expense, credit=self.receivable)
        wizard = self.env['ncollection.account.report.trial.balance'].create(
            {'date_from': date(2025, 1, 1), 'date_to': date(2025, 12, 31)})
        rows = self._rows(wizard)
        total = rows[-1]
        self.assertEqual(total['style'], 'grand')
        for name in ('opening', 'closing'):
            self.assertAlmostEqual(total[name + '_debit'], total[name + '_credit'])
        groups = [r for r in rows if r['style'] == 'group']
        accounts = [r for r in rows if r.get('account_id')]
        self.assertGreaterEqual(len(groups), 3)
        for key in ('debit', 'credit', 'closing_debit', 'closing_credit'):
            self.assertAlmostEqual(sum(r[key] for r in groups), sum(r[key] for r in accounts), msg=key)
            self.assertAlmostEqual(total[key], sum(r[key] for r in accounts), msg=key)
        self.assertEqual([c['group'] for c in wizard._nc_columns()[1:]][::2],
                         [c['group'] for c in wizard._nc_columns()[1:]][1::2], 'every balance has its pair')

    def test_the_balance_sheet_lists_accounts_by_kind_with_a_total_under_each_group(self):
        """Presentation only: each "Total" is its group's own figure, the kinds of a bucket add up to it, and a heading
        that is closed by a total is printed without its figure."""
        self._entry(date(2025, 6, 1), 60.0, debit=self.company_data['default_account_assets'], credit=self.receivable)
        wizard = self.env['ncollection.account.report.balance.sheet'].create(
            {'date_from': date(2025, 1, 1), 'date_to': date(2025, 12, 31)})
        self.assertEqual(wizard.comparison_type, 'none', 'one period unless a comparison is asked for')
        raw, rows = wizard._nc_compute_lines(), self._rows(wizard)
        by_key = {r['key']: r for r in rows if r.get('key')}
        self.assertEqual(sum(r['current_amount'] for r in rows if r.get('account_id')),
                         sum(r['current_amount'] for r in raw if r.get('account_id')), 'no account lost or repeated')
        kinds = [r for r in rows if str(r.get('key')).startswith('group_type_') and r['level'] == 2]
        for bucket in ('current_assets', 'fixed_assets', 'current_liabilities'):
            start = rows.index(by_key[bucket]) + 1
            inside = []
            while start < len(rows) and rows[start]['level'] > 1:
                inside.append(rows[start])
                start += 1
            mine = [r for r in kinds if any(r is x for x in inside)]
            self.assertAlmostEqual(sum(r['current_amount'] for r in mine), by_key[bucket]['current_amount'], 2, bucket)
        for row in (r for r in rows if r['style'] == 'subtotal' and r['closes']):
            self.assertAlmostEqual(row['current_amount'], by_key[row['closes']]['current_amount'])
            self.assertTrue(by_key[row['closes']]['totalled'])
        printed = wizard._nc_export_payload()['rows'][0]
        self.assertEqual(printed['cells'][1]['text'], '', 'ASSETS leaves its figure to TOTAL ASSETS')

    # ---- several periods
    def test_each_further_period_has_its_own_column_and_its_own_total(self):
        wizard = self._pl(comparison_type='previous_year', comparison_count=3)
        self.assertEqual([c['key'] for c in wizard._nc_columns()],
                         ['label', 'current_amount', 'previous_amount', 'period_2', 'period_3'])
        self.assertEqual([c['label'] for c in wizard._nc_columns()[1:]], ['2025', '2024', '2023', '2022'])
        net = next(r for r in self._rows(wizard) if r.get('key') == 'net_profit')
        self.assertEqual([net[k] for k in ('current_amount', 'previous_amount', 'period_2', 'period_3')],
                         [400.0, 300.0, 200.0, 100.0])

    def test_an_account_used_only_in_an_earlier_period_is_shown(self):
        only_then = self.copy_account(self.revenue)
        self._entry(date(2023, 7, 1), 70.0, credit=only_then)
        rows = self._rows(self._pl(comparison_type='previous_year', comparison_count=2))
        mine = [r for r in rows if r.get('account_id') == only_then.id]
        self.assertEqual(len(mine), 1)
        self.assertEqual([mine[0][k] for k in ('current_amount', 'previous_amount', 'period_2')], [0.0, 0.0, 70.0])
        self.assertTrue(all(r['period_2'] is not None for r in rows if r['style'] != 'section'))

    # ---- cash basis
    def test_cash_basis_counts_an_invoice_as_far_as_it_is_paid(self):
        invoice = self.init_invoice('out_invoice', invoice_date=date(2026, 3, 1), amounts=[1000.0], post=True)
        year = {'date_from': date(2026, 1, 1), 'date_to': date(2026, 12, 31)}

        def net(**kw):
            rows = self._pl(**dict(year, **kw))._nc_compute_lines()
            return next(r['current_amount'] for r in rows if r.get('key') == 'net_profit')
        self.assertAlmostEqual(net(), 1000.0)
        self.assertAlmostEqual(net(basis='cash'), 0.0)
        self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids).create(
            {'amount': invoice.amount_total / 4, 'payment_date': date(2026, 4, 1)})._create_payments()
        self.assertAlmostEqual(net(basis='cash'), 250.0)
        self.assertAlmostEqual(net(basis='cash', date_to=date(2026, 3, 31)), 0.0, msg='paid after the period')
        sheet = self.env['ncollection.account.report.balance.sheet'].create(
            dict(year, basis='cash', comparison_type='none'))
        rows = {r['key']: r['current_amount'] for r in sheet._nc_compute_lines() if r.get('key')}
        self.assertAlmostEqual(rows['assets_total'], rows['liabilities_equity_total'], msg='the sheet still balances')

    # ---- unit
    def test_the_unit_changes_how_amounts_are_written_only(self):
        wizard = self._pl(amount_unit='thousands')
        self.assertEqual(wizard._nc_format_amount(-12345.67), '(12)')
        self.assertIn('thousands', wizard._nc_currency_note())
        payload = wizard._nc_export_payload()
        self.assertIn(400.0, [c['value'] for r in payload['rows'] for c in r['cells']])

    # ---- notes
    def test_a_note_belongs_to_the_line_and_is_printed(self):
        filters = {'date_from': '2025-01-01', 'date_to': '2025-12-31', 'comparison_type': 'none'}
        run = self.Service.nc_report_run(self.PL._name, filters)
        key = 'account_id:%s' % self.revenue.id
        notes = self.Service.nc_report_note_save(self.PL._name, run['wizard']['id'], key, ' Two shops closed ')
        self.assertEqual(notes, [{'key': key, 'number': 1, 'text': 'Two shops closed'}])
        again = self.Service.nc_report_run(self.PL._name, dict(filters, date_from='2025-04-01'))
        self.assertEqual(again['notes'], notes, 'the same line in another run')
        printed = self.PL.browse(again['wizard']['id'])._nc_print_payload()
        self.assertEqual([text for _n, text in printed['notes']], ['Two shops closed'])
        self.assertEqual(self.Service.nc_report_note_save(self.PL._name, run['wizard']['id'], key, ''), [])

    def test_a_reader_may_read_notes_but_not_write_them(self):
        run = self.Service.nc_report_run(self.PL._name, {'date_from': '2025-01-01', 'date_to': '2025-12-31'})
        user = new_test_user(self.env, 'nc_layout_reader', groups='base.group_user,account.group_account_readonly')
        year = {'date_from': '2025-01-01', 'date_to': '2025-12-31'}
        own = self.Service.with_user(user).nc_report_run(self.PL._name, year)
        self.assertFalse(own['can_note'])
        with self.assertRaises(AccessError):
            self.Service.with_user(user).nc_report_note_save(
                self.PL._name, own['wizard']['id'], 'key:net_profit', 'x')
        self.assertTrue(run['can_note'])

    # ---- unposted entries
    def test_unposted_entries_are_announced_and_listed(self):
        filters = {'date_from': '2030-01-01', 'date_to': '2030-12-31'}
        draft = self._entry(date(2030, 2, 2), 10.0, post=False)
        run = self.Service.nc_report_run(self.PL._name, filters)
        self.assertTrue(run['unposted'])
        action = self.Service.nc_report_unposted(self.PL._name, run['wizard']['id'])
        self.assertIn(draft, self.env['account.move'].search(action['domain']))
