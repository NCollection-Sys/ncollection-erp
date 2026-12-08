# -*- coding: utf-8 -*-
"""Requirements 05 / 06 / 07 after 56b1422e: Vendor Bill Print, the print language / bilingual / direction honoured,
and the Arabic Accounting app name on every Arabic variant (also one activated after install)."""
import re

from lxml import etree

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestNinePrintAndName(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('ar_001')
        cls.env['ir.module.module']._load_module_terms(
            ['account', 'ncollection_account_core', 'ncollection_branding'], ['ar_001'], overwrite=False)
        cls.invoice = cls.init_invoice('out_invoice', products=cls.product_a, post=True)
        cls.bill = cls.init_invoice('in_invoice', products=cls.product_a, post=True)

    def _html(self, move):
        html = self.env['ir.actions.report']._render_qweb_html('account.account_invoices', move.ids)[0].decode()
        return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', html)), html

    def _setting(self, move, **vals):
        Setting = self.env['ncollection.move.print.setting']
        setting = Setting.search([('move_id', '=', move.id)]) or Setting.create({'move_id': move.id})
        setting.write(vals)

    def test_vendor_bill_has_a_print_button_and_prints(self):
        arch = etree.fromstring(self.env['account.move'].with_context(default_move_type='in_invoice').get_views(
            [(False, 'form')])['views']['form']['arch'])
        buttons = arch.xpath("//header/button[@name='action_print_pdf']")
        self.assertTrue(any('in_invoice' in (b.get('invisible') or '') for b in buttons))
        action = self.bill.action_print_pdf()
        # the report itself, or Odoo's one-time document-layout chooser that then prints it
        self.assertIn(action.get('type'), ('ir.actions.report', 'ir.actions.act_window'))

    def test_language_bilingual_and_direction_follow_the_print_settings(self):
        self._setting(self.invoice, print_lang='en_US', language_mode='single')
        text, _html = self._html(self.invoice)
        self.assertIn('Due Date', text)
        self._setting(self.invoice, print_lang='ar_001', language_mode='single')
        text, html = self._html(self.invoice)
        self.assertNotIn('Due Date', text)
        self.assertIn('dir="rtl"', html)
        self._setting(self.invoice, print_lang='en_US', language_mode='bilingual')
        self.assertEqual(self.invoice._nc_print_langs(), ('en_US', 'ar_001'))
        text, html = self._html(self.invoice)
        self.assertIn('Due Date /', text)
        self.assertIn('dir="ltr"', html)
        self._setting(self.invoice, direction='rtl')
        self.assertEqual(self.invoice._nc_print_direction(), 'rtl')

    def test_client_cannot_force_bilingual(self):
        self._setting(self.invoice, print_lang='en_US', language_mode='single')
        html = self.env['ir.actions.report'].with_context(nc_bilingual='ar_001')._render_qweb_html(
            'account.account_invoices', self.invoice.ids)[0].decode()
        self.assertNotIn('Due Date /', re.sub(r'<[^>]+>', ' ', html))

    def test_accounting_app_is_named_in_every_arabic_variant(self):
        menu = self.env.ref('account.menu_finance')
        self.env['res.lang']._activate_lang('ar_SY')
        self.env['ir.module.module']._load_module_terms(['account'], ['ar_SY'], overwrite=True)
        self.assertEqual(menu.with_context(lang='ar_SY').name, 'المحاسبة')
        self.assertEqual(menu.with_context(lang='ar_001').name, 'المحاسبة')
        self.assertEqual(menu.with_context(lang='en_US').name, 'Accounting')


@tagged('post_install', '-at_install')
class TestPrintLanguageFollowsUser(TestNinePrintAndName):
    """N07: with no explicit choice an invoice prints in the PRINTING USER's language, whatever the customer's."""

    def _as(self, lang):
        self.env.user.lang = lang
        self.invoice.partner_id.lang = 'en_US'
        return self._html(self.invoice)

    def test_same_invoice_prints_arabic_for_arabic_user_and_english_for_english_user(self):
        self.assertEqual(self.env['ncollection.document.type']._fields['nc_print_lang'].default(None), 'user')
        text, html = self._as('ar_001')
        self.assertEqual(self.invoice._nc_print_langs(), ('ar_001', False))
        self.assertNotIn('Due Date', text)
        self.assertIn('dir="rtl"', html)
        text, html = self._as('en_US')
        self.assertIn('Due Date', text)
        self.assertIn('dir="ltr"', html)

    def test_explicit_language_override_is_kept(self):
        self._setting(self.invoice, print_lang='en_US', language_mode='single')
        text, html = self._as('ar_001')
        self.assertIn('Due Date', text)
        self.assertIn('dir="ltr"', html)
