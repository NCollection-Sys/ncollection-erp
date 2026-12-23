# -*- coding: utf-8 -*-
"""REQ-006 C4 / C5 / B3 / A10 / B1 on quotations / sales orders: this document's own
Print Settings reach the printed document and no other, the image column,
Form Layout, and default lines nobody typed into."""
import base64

from lxml import etree, html

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

PNG = base64.b64encode(bytes.fromhex(
    '89504e470d0a1a0a0000000d4948445200000001000000010806000000'
    '1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082'))


@tagged('post_install', '-at_install', 'req006')
class TestReq006PrintAndLayout(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Synthetic Partner', 'street': 'Partner Street 7'})
        # a company footer in three zones: a document's own footer text must win over it under every layout
        cls.env.company.write({'nc_footer_left': '<p>ZONE-LEFT</p>'})
        discount_group = cls.env.ref('sale.group_discount_per_so_line', raise_if_not_found=False)
        if discount_group:                                       # the Disc.% column belongs to this group
            cls.env.user.write({'group_ids': [(4, discount_group.id)]})
        cls.product = cls.env['product.product'].create({'name': 'Boxed Item', 'image_1920': PNG})
        cls.order = cls._order()
        cls.other = cls._order()
        cls.Setting = cls.env['ncollection.sale.print.setting']

    @classmethod
    def _order(cls):
        return cls.env['sale.order'].create({
            'partner_id': cls.partner.id, 'note': '<p>Synthetic note</p>',
            'order_line': [
                Command.create({'display_type': 'line_section', 'name': 'Section A', 'product_uom_qty': 0}),
                Command.create({'product_id': cls.product.id, 'name': 'Boxed Item', 'product_uom_qty': 2,
                                'price_unit': 100.0})]})

    def _html(self, order):
        report = order._nc_print_report()
        body = report.with_context(**order._nc_print_context())._render_qweb_html(report.report_name, order.ids)[0]
        return body.decode()

    def _hidden(self, body, cell):
        """The cell is on the page and a rule of this document hides it."""
        tree = html.fromstring(body)
        self.assertTrue(tree.xpath("//*[@name='%s']" % cell), cell + ' is a named cell of the report')
        css = ' '.join(tree.xpath('//style/text()'))
        return '[name="%s"]' % cell in css

    def _layout(self, key):
        self.env.company.external_report_layout_id = self.env.ref(key).id if '.' in key else False

    def test_settings_reach_this_document_only_under_every_layout(self):
        self.Setting.create({'order_id': self.order.id, 'title': 'SPECIAL OFFER', 'show_quantity': 'hide',
                             'show_notes': 'hide', 'primary_color': '#AA1122', 'footer_text': 'My own footer'})
        layouts = self.env['report.layout'].search([])
        self.assertTrue(layouts)
        for layout in layouts:
            self.env.company.external_report_layout_id = layout.view_id
            mine, others = self._html(self.order), self._html(self.other)
            name = layout.view_id.key
            self.assertIn('SPECIAL OFFER', mine, name)
            self.assertTrue(self._hidden(mine, 'td_product_quantity'), name)
            self.assertNotIn('Synthetic note', mine, name)
            self.assertIn('My own footer', mine, name)
            self.assertNotIn('SPECIAL OFFER', others, name)
            self.assertFalse(self._hidden(others, 'td_product_quantity'), name)
            self.assertIn('Synthetic note', others, name)
            self.assertNotIn('My own footer', others, name)
            self.assertNotIn('ZONE-LEFT', mine, name)
            self.assertIn('ZONE-LEFT', others, name)

    def test_product_image_column(self):
        self.assertNotIn('td_nc_product_image"', self._html(self.order).split('</style>')[-1])
        self.Setting.create({'order_id': self.order.id, 'show_product_image': 'show', 'product_image_width': 25,
                             'product_image_height': 15})
        tree = html.fromstring(self._html(self.order))
        cells = tree.xpath("//td[@name='td_nc_product_image']//img")
        self.assertEqual(len(cells), 1, 'the product line only, never a section')
        self.assertTrue(cells[0].get('src').startswith('data:image/'))
        self.assertIn('25', tree.xpath("//th[@name='th_nc_product_image']")[0].get('style'))

    def test_page_language_and_direction(self):
        setting = self.Setting.create({'order_id': self.order.id, 'paper_size': 'A5', 'orientation': 'Landscape',
                                       'direction': 'rtl'})
        paper = self.env['report.paperformat'].browse(self.order._nc_print_context()['nc_print_paperformat_id'])
        self.assertEqual((paper.format, paper.orientation), ('A5', 'Landscape'))
        self.assertNotIn('nc_print_paperformat_id', self.other._nc_print_context())
        tree = html.fromstring(self._html(self.order))
        self.assertEqual(tree.xpath("//div[contains(concat(' ', @class, ' '), ' page ')]")[0].get('dir'), 'rtl')
        self.env['res.lang']._activate_lang('ar_001')
        # the partner's language is the default, the document's own choice wins
        self.assertEqual(self.other._nc_print_langs()[0], 'en_US')
        self.partner.lang = 'ar_001'
        self.assertEqual(self.other._nc_print_langs()[0], 'ar_001')
        setting.print_lang = 'user'
        self.assertEqual(self.order._nc_print_langs()[0], 'en_US')
        self.partner.lang = 'en_US'
        setting.print_lang = 'ar_001'
        self.assertEqual(self.order._nc_print_langs()[0], 'ar_001')
        setting.language_mode = 'bilingual'
        self.assertEqual(self.order._nc_print_langs(), ('ar_001', 'en_US'))

    def test_values_are_validated_and_one_row_per_document(self):
        for bad in ({'primary_color': 'red;}'}, {'font_size': 40}, {'paper_size': 'A4'}):
            with self.assertRaises(ValidationError):
                self.Setting.create(dict(bad, order_id=self.order.id))
        setting = self.Setting.create({'order_id': self.order.id})
        with self.assertRaises(ValidationError):
            setting.order_id = self.other
        with self.assertRaises(ValidationError):
            setting.template_id = self.env['ncollection.document.type'].create({'name': 'Nothing', 'code': 'req006x'})

    def test_reset_and_access(self):
        action = self.order.action_nc_print_settings()
        self.assertEqual((action['res_model'], action['res_id']), (self.Setting._name, False))
        setting = self.Setting.create({'order_id': self.order.id, 'title': 'X'})
        self.assertEqual(self.order.action_nc_print_settings()['res_id'], setting.id)
        setting.action_reset()
        self.assertFalse(setting.exists())
        stranger = new_test_user(self.env, login='req006_stranger', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.Setting.with_user(stranger).create({'order_id': self.order.id})

    def test_untouched_default_lines_are_never_stored(self):
        vals = {'partner_id': self.partner.id, 'order_line': [
            Command.create({'nc_placeholder': True}),
            Command.create({'nc_placeholder': True, 'product_id': self.product.id, 'product_uom_qty': 1}),
            Command.create({'nc_placeholder': False, 'product_id': self.product.id, 'product_uom_qty': 3})]}
        order = self.env['sale.order'].create(vals)
        self.assertEqual(order.order_line.mapped('product_uom_qty'), [1, 3])
        order.write({'order_line': [Command.create({'nc_placeholder': True})]})
        self.assertEqual(len(order.order_line), 2)
        self.assertEqual(len(vals['order_line']), 3, "the caller's values are not modified")

    def test_form_layout_reaches_the_order_form(self):
        if 'ncollection.form.layout' not in self.env:
            self.assertNotIn('ncollection_account_invoice_layout', self.env.registry._init_modules)
            return
        Layout = self.env['ncollection.form.layout']
        Layout.search([('form_type', '=', 'sale_order')]).unlink()
        layout = Layout.create({'form_type': 'sale_order', 'empty_lines': 4})
        rows = layout.nc_manager_data()['items']
        by = {(r['kind'], r['name']): r for r in rows}
        self.assertIn(('line_column', 'product_uom_qty'), by)
        self.assertTrue(by[('field', 'partner_id')]['protected'])
        by[('field', 'client_order_ref')].update(label='Our own label', default_value='REF-1')
        by[('line_column', 'discount')]['hidden'] = True
        layout.nc_manager_save(rows)
        arch = etree.fromstring(self.env['sale.order'].get_views([(False, 'form')])['views']['form']['arch'])
        self.assertTrue(arch.xpath("//field[@name='client_order_ref'][@string='Our own label']"))
        column = arch.xpath("//field[@name='order_line']/list/field[@name='discount']")[0]
        self.assertEqual(column.get('column_invisible'), '1')
        self.assertEqual(self.env['sale.order'].default_get(['client_order_ref']).get('client_order_ref'), 'REF-1')
        self.assertFalse(self._order()['client_order_ref'], 'an API create never receives form defaults')
        self.assertEqual(Layout.nc_line_settings('sale_order')['empty_lines'], 4)
        by[('field', 'partner_id')]['hidden'] = True
        with self.assertRaises(ValidationError):
            layout.nc_manager_save(rows)
        layout.action_reset_layout()
        arch = etree.fromstring(self.env['sale.order'].get_views([(False, 'form')])['views']['form']['arch'])
        self.assertFalse(arch.xpath("//field[@name='client_order_ref'][@string='Our own label']"))
