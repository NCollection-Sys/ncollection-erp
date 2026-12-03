# -*- coding: utf-8 -*-
"""R03 (release twelve): the printed invoice's Product Image column - off by default, on through the Print Template
or this document's Print Settings, sized from them, an empty cell (never a broken image) for a product with none."""
import base64
import io

from lxml import html as lhtml

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (60, 30), (200, 30, 30)).save(buf, format='PNG')
    return base64.b64encode(buf.getvalue())


@tagged('post_install', '-at_install')
class TestPrintProductImage(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.with_image = cls.env['product.product'].create({'name': 'Pictured', 'image_1920': _png()})
        cls.without = cls.env['product.product'].create({'name': 'Plain'})

    def _invoice(self, move_type='out_invoice'):
        move = self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [
                Command.create({'product_id': self.with_image.id, 'quantity': 1, 'price_unit': 10, 'tax_ids': []}),
                Command.create({'product_id': self.without.id, 'quantity': 2, 'price_unit': 5, 'tax_ids': [],
                                'name': 'A long description\n' * 40}),
            ]})
        move.action_post()
        return move

    def _cells(self, move):
        report = self.env.ref('account.account_invoices')
        body = report._render_qweb_html(report.report_name, move.ids)[0]
        tree = lhtml.fromstring(body)
        return tree.xpath('//th[@name="th_nc_product_image"]'), tree.xpath('//td[@name="td_nc_product_image"]')

    def test_off_by_default(self):
        move = self._invoice()
        self.assertFalse(move._nc_print_product_image()['show'])
        heads, cells = self._cells(move)
        self.assertFalse(heads)
        self.assertFalse(cells)

    def test_document_override_shows_images_sized_and_no_broken_image(self):
        for move_type in ('out_invoice', 'in_invoice', 'out_refund', 'in_refund'):
            with self.subTest(move_type=move_type):
                move = self._invoice(move_type)
                setting = self.env['ncollection.move.print.setting'].create({
                    'move_id': move.id, 'show_product_image': 'show',
                    'product_image_width': 40, 'product_image_height': 25})
                self.assertEqual(move._nc_print_product_image(), {'show': True, 'w': 40.0, 'h': 25.0})
                heads, cells = self._cells(move)
                self.assertEqual(len(heads), 1)
                self.assertEqual(len(cells), 2)
                self.assertEqual(len(cells[0].xpath('.//img')), 1)
                self.assertTrue(cells[0].xpath('.//img/@src')[0].startswith('data:image/'))
                self.assertFalse(cells[1].xpath('.//img'), 'no image -> empty cell, no broken image')
                self.assertIn('width: 40.0mm', cells[0].get('style'))
                setting.show_product_image = 'hide'
                self.assertFalse(self._cells(move)[1])

    def test_template_switch_and_clamped_size(self):
        move = self._invoice()
        kind = self.env['ncollection.document.type']._nc_kind_of(move)
        self.assertTrue(kind, 'the seeded Print Template of customer invoices')
        kind.write({'nc_show_product_image': True, 'nc_product_image_width': 500, 'nc_product_image_height': 0})
        self.assertEqual(move._nc_print_product_image(), {'show': True, 'w': 80.0, 'h': 20.0})
        self.assertEqual(len(self._cells(move)[1]), 2)
        self.env['ncollection.move.print.setting'].create({'move_id': move.id, 'show_product_image': 'hide'})
        self.assertFalse(self._cells(move)[1], 'the document override wins over the template')
