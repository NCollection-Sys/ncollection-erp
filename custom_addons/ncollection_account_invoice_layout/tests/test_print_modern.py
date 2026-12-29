# -*- coding: utf-8 -*-
"""The Modern document layout prints the booked invoice, and only where it was chosen."""

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..models.print_modern import LAYOUT, TEMPLATE


@tagged('post_install', '-at_install')
class TestPrintModern(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.modern = cls.env.ref('ncollection_branding.report_layout_nc_modern').view_id
        cls.product_a.default_code = 'CODE-A'
        cls.move = cls.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': cls.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [
                Command.create({'display_type': 'line_section', 'name': 'Part one'}),
                Command.create({'product_id': cls.product_a.id, 'name': '[CODE-A] Chair\nblue, wood', 'quantity': 3,
                                'price_unit': 100.0, 'discount': 10.0,
                                'tax_ids': [Command.set(cls.company_data['default_tax_sale'].ids)]}),
                Command.create({'display_type': 'line_note', 'name': 'Handle with care'}),
            ]})
        cls.move.action_post()

    def _choose(self):
        self.company.external_report_layout_id = self.modern
        self.assertEqual(self.modern.key, LAYOUT)

    def _html(self):
        return self.env['ir.actions.report']._render_qweb_html('account.report_invoice', self.move.ids)[0].decode()

    def test_only_the_company_that_chose_it(self):
        self.assertNotEqual(self.move._get_name_invoice_report(), TEMPLATE)
        self._choose()
        self.assertEqual(self.move._get_name_invoice_report(), TEMPLATE)

    def test_rows_are_the_booked_lines(self):
        self._choose()
        rows = self.move._nc_modern_invoice()['rows']
        self.assertEqual([row['kind'] for row in rows], ['line_section', 'product', 'line_note'])
        row = rows[1]
        self.assertEqual((row['number'], row['code'], row['head'], row['more'], row['discount']),
                         (1, 'CODE-A', 'Chair', 'blue, wood', '10%'))
        self.assertIn('270.00', row['amount'])

    def test_it_prints_the_totals_and_the_number(self):
        self._choose()
        html = self._html()
        for text in (self.move.name, 'Part one', 'Chair', 'Handle with care', '270.00'):
            self.assertIn(text, html)

    def test_a_column_hidden_in_print_settings_does_not_print(self):
        self._choose()
        options = self.env['ncollection.document.type']._nc_print_options(self.move, self.company)
        columns = self.move._nc_modern_invoice()
        self.assertTrue(columns['columns']['discount'])
        hidden = dict(options, hidden_cells=['td_discount', 'td_taxes'])
        self.patch(type(self.env['ncollection.document.type']), '_nc_print_options', lambda *a, **k: hidden)
        columns = self.move._nc_modern_invoice()
        self.assertFalse(columns['columns']['discount'] or columns['columns']['taxes'])
