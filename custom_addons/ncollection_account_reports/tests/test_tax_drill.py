# -*- coding: utf-8 -*-
"""R03: every VAT 201 / Tax Analysis figure opens EXACTLY its sources, and they add up to it."""
from odoo.exceptions import AccessError
from odoo.tests.common import tagged

from .test_uae_vat_report import TestUaeVatReport


@tagged('post_install', '-at_install', 'financial')
class TestTaxDrill(TestUaeVatReport):

    def _move(self, move_type, partner, tax, price, date='2026-03-15', journal=None):
        move = self.env['account.move'].create({
            'move_type': move_type, 'partner_id': partner.id,
            'journal_id': (journal or (
                self.journal_sale if move_type.startswith('out') else self.journal_purchase)).id,
            'date': date, 'invoice_date': date,
            'invoice_line_ids': [(0, 0, {'name': 'R03', 'price_unit': price, 'tax_ids': [(6, 0, tax.ids)],
                                         'account_id': (self.account_income if move_type.startswith('out')
                                                        else self.account_expense).id})]})
        move.action_post()
        return move

    def _setup_period(self):
        self.inv_dxb = self._move('out_invoice', self.partner_dubai, self.tax_sale_5, 12000.0)
        self.inv_auh = self._move('out_invoice', self.partner_auh, self.tax_sale_5, 20000.0)
        self.refund = self._move('out_refund', self.partner_dubai, self.tax_sale_5, 2000.0, '2026-03-18')
        self.zero = self._move('out_invoice', self.partner_dubai, self.tax_sale_0, 5000.0)
        self.exempt = self._move('out_invoice', self.partner_auh, self.tax_sale_exempt, 700.0)
        self.bill = self._move('in_invoice', self.partner_vendor, self.tax_purchase_5, 6000.0, '2026-03-20')
        self.outside = self._move('out_invoice', self.partner_dubai, self.tax_sale_5, 999.0, '2026-04-02')
        return self.env['ncollection.account.report.uae.vat'].create({
            'company_id': self.company.id, 'date_from': '2026-03-01', 'date_to': '2026-03-31',
            'target_move': 'posted'})

    def _drill(self, wizard, key, column):
        action = self.env['ncollection.report.service'].nc_report_drill_cell(wizard._name, wizard.id, key, column)
        return self.env['ncollection.tax.drill.line'].search(action['domain'])

    def test_each_box_figure_reconciles_to_its_sources(self):
        wizard = self._setup_period()
        rows = {r['box']: r for r in wizard._nc_compute_lines() if r.get('box')}
        for box, row in rows.items():
            self.assertEqual(row.get('nc_cell_drill'), box)
            for column in ('balance', 'vat_amount', 'recoverable_vat'):
                figure = row[column]
                if not figure:
                    continue
                detail = self._drill(wizard, box, column)
                self.assertFalse(detail.filtered('is_difference'), (box, column))
                self.assertAlmostEqual(sum(detail.mapped('amount')), figure, 2, msg=(box, column))

    def test_dubai_box_lists_the_dubai_documents_and_the_credit_note_only(self):
        wizard = self._setup_period()
        base = self._drill(wizard, '1b', 'balance')
        self.assertEqual(set(base.move_id.ids), {self.inv_dxb.id, self.refund.id})
        self.assertAlmostEqual(sum(base.mapped('amount')), 10000.0, 2)     # 12,000 - 2,000 credit note
        vat = self._drill(wizard, '1b', 'vat_amount')
        self.assertTrue(all(vat.move_line_id.mapped('tax_line_id')))         # the booked tax lines themselves
        self.assertAlmostEqual(sum(vat.mapped('amount')), 500.0, 2)
        self.assertNotIn(self.outside, base.move_id | vat.move_id)          # another period never appears
        self.assertEqual(set(vat.mapped('tax_rate')), {5.0})

    def test_recoverable_and_net_payable_boxes(self):
        wizard = self._setup_period()
        rec = self._drill(wizard, '13', 'recoverable_vat')
        self.assertEqual(rec.move_id, self.bill)
        self.assertAlmostEqual(sum(rec.mapped('amount')), 300.0, 2)
        net = self._drill(wizard, '14', 'vat_amount')
        rows = {r['box']: r for r in wizard._nc_compute_lines() if r.get('box')}
        self.assertAlmostEqual(sum(net.mapped('amount')), rows['14']['vat_amount'], 2)
        self.assertLess(min(net.mapped('amount')), 0)                        # input tax enters negatively

    def test_zero_rated_and_exempt_boxes_hold_their_documents(self):
        # an exempt 0 % tax goes to Box 5, not Box 4 (it used to be counted as zero rated)
        wizard = self._setup_period()
        self.assertEqual(self._drill(wizard, '4', 'balance').move_id, self.zero)
        self.assertEqual(self._drill(wizard, '5', 'balance').move_id, self.exempt)

    def test_a_changed_period_changes_the_sources(self):
        wizard = self._setup_period()
        wizard.write({'date_from': '2026-04-01', 'date_to': '2026-04-30'})
        detail = self._drill(wizard, '1b', 'balance')
        self.assertEqual(detail.move_id, self.outside)

    def test_a_user_without_the_company_cannot_drill(self):
        wizard = self._setup_period()
        other = self.setup_other_company()['company']
        user = self.env['res.users'].create({
            'name': 'R03 other', 'login': 'r03_other', 'company_id': other.id, 'company_ids': [(6, 0, other.ids)],
            'group_ids': [(6, 0, [self.env.ref('account.group_account_readonly').id])]})
        with self.assertRaises(AccessError):
            self.env['ncollection.report.service'].with_user(user).nc_report_drill_cell(
                wizard._name, wizard.id, '1b', 'balance')

    def test_tax_analysis_tax_rows_reconcile(self):
        self._setup_period()
        wizard = self.env['ncollection.account.report.tax.analysis'].create({
            'company_id': self.company.id, 'date_from': '2026-03-01', 'date_to': '2026-03-31',
            'target_move': 'posted', 'group_by': 'tax'})
        for row in wizard._nc_compute_lines():
            key = row.get('nc_cell_drill')
            if not key:
                continue
            for column in ('base', 'tax_amount'):
                if not row.get(column):
                    continue
                detail = self._drill(wizard, key, column)
                self.assertFalse(detail.filtered('is_difference'), (key, column))
                self.assertAlmostEqual(sum(detail.mapped('amount')), row[column], 2, msg=(key, column))

    def test_reverse_charge_bill_is_output_and_input(self):
        """Review H1: an imported-services bill under reverse charge is self-accounted: its net and VAT appear in
        Box 3 (output) AND Box 10 (recoverable), so they offset; the drill-down lists the same journal items."""
        Account = self.env['account.account']
        acc_out = Account.search([('company_ids', 'in', self.company.id), ('account_type', '=', 'liability_current')],
                                 limit=1)
        acc_in = Account.search([('company_ids', 'in', self.company.id), ('account_type', '=', 'asset_current')],
                                limit=1)

        def rep():
            return [(5, 0, 0), (0, 0, {'repartition_type': 'base'}),
                    (0, 0, {'repartition_type': 'tax', 'factor_percent': 100, 'account_id': acc_in.id}),
                    (0, 0, {'repartition_type': 'tax', 'factor_percent': -100, 'account_id': acc_out.id})]
        tax_rc = self.env['account.tax'].create({
            'name': '5% Reverse Charge Purchase', 'amount_type': 'percent', 'amount': 5.0,
            'type_tax_use': 'purchase', 'company_id': self.company.id,
            'invoice_repartition_line_ids': rep(), 'refund_repartition_line_ids': rep()})
        bill = self._move('in_invoice', self.partner_vendor, tax_rc, 10000.0, '2026-03-21')
        wizard = self.env['ncollection.account.report.uae.vat'].create({
            'company_id': self.company.id, 'date_from': '2026-03-01', 'date_to': '2026-03-31',
            'target_move': 'posted'})
        rows = {r['box']: r for r in wizard._nc_compute_lines() if r.get('box')}
        self.assertAlmostEqual(rows['3']['balance'], 10000.0, 2)
        self.assertAlmostEqual(rows['3']['vat_amount'], 500.0, 2)
        self.assertAlmostEqual(rows['10']['vat_amount'], 500.0, 2)
        self.assertAlmostEqual(rows['14']['vat_amount'], 0.0, 2, 'reverse charge alone owes nothing net')
        for box, column in (('3', 'balance'), ('3', 'vat_amount'), ('10', 'vat_amount')):
            detail = self._drill(wizard, box, column)
            self.assertEqual(detail.move_id, bill, (box, column))
            self.assertAlmostEqual(sum(detail.mapped('amount')), rows[box][column], 2, msg=(box, column))

    def _chart_tax(self, name, xmlid_suffix):
        """A tax carrying the UAE chart's own identity (account.<company>_<suffix>) and name, as the Odoo UAE chart
        loads it: no keyword in the name, a 5 % rate, +100 % / -100 % repartition."""
        Account = self.env['account.account']
        acc_out = Account.search([('company_ids', 'in', self.company.id), ('account_type', '=', 'liability_current')],
                                 limit=1)
        acc_in = Account.search([('company_ids', 'in', self.company.id), ('account_type', '=', 'asset_current')],
                                limit=1)

        def rep():
            return [(5, 0, 0), (0, 0, {'repartition_type': 'base'}),
                    (0, 0, {'repartition_type': 'tax', 'factor_percent': 100, 'account_id': acc_in.id}),
                    (0, 0, {'repartition_type': 'tax', 'factor_percent': -100, 'account_id': acc_out.id})]
        tax = self.env['account.tax'].create({
            'name': name, 'amount_type': 'percent', 'amount': 5.0, 'type_tax_use': 'purchase',
            'company_id': self.company.id,
            'invoice_repartition_line_ids': rep(), 'refund_repartition_line_ids': rep()})
        self.env['ir.model.data'].create({'module': 'account', 'model': 'account.tax', 'res_id': tax.id,
                                          'name': '%d_%s' % (self.company.id, xmlid_suffix)})
        return tax

    def test_uae_chart_reverse_charge_and_postponed_import(self):
        """D1 (post-release a545af4a): the UAE chart's "5% R C" and "5% EX P" were read as standard purchases by
        their 5 % rate (Box 9) and Box 3 / 6 / 10 stayed empty. Their identity decides now."""
        rc = self._chart_tax('5% R C', 'uae_purchase_tax_reverse_charge')
        pp = self._chart_tax('5% EX P', 'uae_purchase_postponed_tax')
        Report = self.env['ncollection.account.report.uae.vat']
        self.assertEqual(Report._nc_vat_kind(rc), 'reverse')
        self.assertEqual(Report._nc_vat_kind(pp), 'postponed')
        self.assertEqual(Report._nc_vat_kind(self.tax_purchase_5), 'standard')
        self._move('in_invoice', self.partner_vendor, rc, 1000.0, '2026-03-21')
        self._move('in_invoice', self.partner_vendor, pp, 400.0, '2026-03-22')
        self._move('in_invoice', self.partner_vendor, self.tax_purchase_5, 200.0, '2026-03-23')
        wizard = Report.create({'company_id': self.company.id, 'date_from': '2026-03-01', 'date_to': '2026-03-31',
                                'target_move': 'posted'})
        rows = {r['box']: r for r in wizard._nc_compute_lines() if r.get('box')}
        self.assertAlmostEqual(rows['3']['balance'], 1000.0, 2)
        self.assertAlmostEqual(rows['3']['vat_amount'], 50.0, 2)
        self.assertAlmostEqual(rows['6']['balance'], 400.0, 2)
        self.assertAlmostEqual(rows['6']['vat_amount'], 20.0, 2)
        self.assertAlmostEqual(rows['9']['balance'], 200.0, 2)
        self.assertAlmostEqual(rows['9']['vat_amount'], 10.0, 2)
        self.assertAlmostEqual(rows['10']['balance'], 1400.0, 2)
        self.assertAlmostEqual(rows['10']['vat_amount'], 70.0, 2)
        self.assertAlmostEqual(rows['14']['vat_amount'], -10.0, 2, 'self-accounted VAT offsets; Box 9 is due back')
        for box, column in (('3', 'vat_amount'), ('6', 'vat_amount'), ('10', 'balance'), ('10', 'vat_amount')):
            self.assertAlmostEqual(sum(self._drill(wizard, box, column).mapped('amount')), rows[box][column], 2,
                                   msg=(box, column))
