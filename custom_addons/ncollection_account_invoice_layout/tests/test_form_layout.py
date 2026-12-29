# -*- coding: utf-8 -*-
"""Requirements 08 / 09 / 10: Form Layout & Field Management reaches the real form (label, hidden, order, tabs,
line columns), never hides a protected field, stays in its company, and its defaults apply to NEW documents only
without overriding what the action / user gave."""
from lxml import etree

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestFormLayout(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Layout = cls.env['ncollection.form.layout']
        cls.layout = cls.Layout.create({'form_type': 'out_invoice', 'empty_lines': 5,
                                        'image_width_mm': 40, 'image_height_mm': 25})
        cls.layout.action_load_items()

    def _arch(self, move_type='out_invoice', company=None):
        Move = self.env['account.move'].with_context(default_move_type=move_type)
        if company:
            Move = Move.with_company(company)
        return etree.fromstring(Move.get_views([(False, 'form')])['views']['form']['arch'])

    def _item(self, kind, name):
        return self.layout.item_ids.filtered(lambda i: i.kind == kind and i.name == name)

    def test_items_are_loaded_from_the_real_form(self):
        kinds = set(self.layout.item_ids.mapped('kind'))
        self.assertEqual(kinds, {'field', 'tab', 'line_column'})
        self.assertTrue(self._item('field', 'ref'))
        self.assertTrue(self._item('line_column', 'quantity'))

    def test_rename_hide_and_tab_reach_the_form_and_only_this_type(self):
        self._item('field', 'ref').write({'label': 'Customer PO'})
        if self._item('field', 'invoice_origin'):
            self._item('field', 'invoice_origin').write({'hidden': True})
        tab = self.layout.item_ids.filtered(lambda i: i.kind == 'tab')[:1]
        tab.write({'label': 'More Details'})
        if self._item('line_column', 'discount'):
            self._item('line_column', 'discount').write({'label': 'Disc %'})
        arch = self._arch()
        self.assertTrue(arch.xpath("//field[@name='ref'][@string='Customer PO']"))
        self.assertTrue(arch.xpath("//page[@name='%s'][@string='More Details']" % tab.name))
        other = self._arch('in_invoice')
        self.assertFalse(other.xpath("//field[@name='ref'][@string='Customer PO']"), 'a bill keeps its own form')

    def test_protected_fields_can_never_be_hidden(self):
        with self.assertRaises(ValidationError):
            self._item('field', 'partner_id').write({'hidden': True})
        with self.assertRaises(ValidationError):
            self._item('line_column', 'price_unit').write({'hidden': True})

    def test_hidden_field_keeps_server_rules(self):
        item = self._item('field', 'ref')
        item.write({'hidden': True})
        arch = self._arch()
        self.assertTrue(arch.xpath("//field[@name='ref'][@invisible='1']"))
        move = self.init_invoice('out_invoice', products=self.product_a)
        move.ref = 'still stored'
        self.assertEqual(move.ref, 'still stored')

    def test_defaults_apply_to_new_documents_only_and_never_override_context(self):
        term = self.env.ref('account.account_payment_term_30days')
        self._item('field', 'invoice_payment_term_id').write({'default_value': str(term.id)})
        Move = self.env['account.move'].with_context(default_move_type='out_invoice')
        self.assertEqual(Move.default_get(['invoice_payment_term_id'])['invoice_payment_term_id'], term.id)
        immediate = self.env.ref('account.account_payment_term_immediate')
        explicit = Move.with_context(default_invoice_payment_term_id=immediate.id).default_get(
            ['invoice_payment_term_id'])
        self.assertEqual(explicit['invoice_payment_term_id'], immediate.id, 'the action / user default wins')
        with self.assertRaises(ValidationError):
            self._item('field', 'journal_id').write({'default_value': '1'}) if self._item('field', 'journal_id') \
                else self._item('field', 'partner_id').write({'default_value': 'not-an-id'})

    def test_line_defaults_and_settings(self):
        self._item('line_column', 'quantity').write({'default_value': '3'})
        arch = self._arch()
        lines = arch.xpath("//field[@name='invoice_line_ids']")[0]
        self.assertIn("'default_quantity': 3.0", lines.get('context'))
        settings = self.Layout.nc_line_settings('out_invoice')
        self.assertEqual(settings['empty_lines'], 5)
        self.assertEqual((settings['image_width_px'], settings['image_height_px']), (151, 94))

    def test_another_company_is_never_affected(self):
        self._item('field', 'ref').write({'label': 'Customer PO'})
        other = self.setup_other_company()['company']
        self.assertFalse(self._arch(company=other).xpath("//field[@name='ref'][@string='Customer PO']"))
        self.assertEqual(self.Layout.with_company(other).nc_line_settings('out_invoice')['empty_lines'], 0)

    def test_product_image_and_duplicate_are_on_the_invoice_lines(self):
        arch = self._arch()
        image = arch.xpath("//field[@name='invoice_line_ids']/list/field[@name='nc_product_image']")
        self.assertEqual([node.get('optional') for node in image], ['hide'])  # off by default, one tick away
        self.assertTrue(arch.xpath("//field[@name='invoice_line_ids']/list/widget[@name='nc_duplicate_line']"))

    def test_payment_layout(self):
        layout = self.Layout.create({'form_type': 'customer_inbound'})
        layout.action_load_items()
        memo = layout.item_ids.filtered(lambda i: i.name == 'memo')
        memo.write({'label': 'Receipt Description', 'default_value': 'Received with thanks'})
        Payment = self.env['account.payment'].with_context(default_payment_type='inbound',
                                                           default_partner_type='customer')
        arch = etree.fromstring(Payment.get_views([(False, 'form')])['views']['form']['arch'])
        self.assertTrue(arch.xpath("//field[@name='memo'][@string='Receipt Description']"))
        self.assertEqual(Payment.default_get(['memo'])['memo'], 'Received with thanks')

    def test_defaults_never_reach_api_or_import_creates(self):
        item = self._item('field', 'narration') or self.env['ncollection.form.layout.item'].create(
            {'layout_id': self.layout.id, 'kind': 'field', 'name': 'narration'})
        item.write({'default_value': 'Layout terms'})
        Move = self.env['account.move'].with_context(default_move_type='out_invoice')
        self.assertEqual(Move.default_get(['narration'])['narration'], 'Layout terms', 'a NEW form gets it')
        created = Move.create({'partner_id': self.partner_a.id})
        self.assertFalse(created.narration and 'Layout terms' in str(created.narration),
                         'an API / import create never gets a layout default')
