# -*- coding: utf-8 -*-
"""Requirement 11: every Print Settings option reaches the printed document under EVERY company layout.

Measured defect: Unit Price stayed printed with "Hide" chosen, because the options were applied only by the NCollection
layout and the company printed with one of Odoo's own layouts. Each option is checked on the RENDERED report (the same
render Print / Preview / View use), for the NCollection layout and for Odoo's layouts, plus the precedence
document > Print Template > company layout (Default = inherit, Show / Hide = override).
"""
import re

from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import tagged

LAYOUTS = ('ncollection_branding.external_layout_nc', 'web.external_layout_standard', 'web.external_layout_boxed',
           'web.external_layout_bold', 'web.external_layout_striped', 'web.external_layout_bubble',
           'web.external_layout_wave', 'web.external_layout_folder')


@tagged('post_install', '-at_install')
class TestPrintSettingsAnyLayout(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.DocType = cls.env['ncollection.document.type']
        cls.env.company.write({'street': '1 Marina Walk', 'city': 'Dubai', 'report_footer': 'COMPANY-FOOTER'})
        cls.move = cls.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': cls.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'name': 'Goods', 'quantity': 3, 'price_unit': 70.0,
                                                 'tax_ids': [Command.clear()]})]})
        cls.move.action_post()

    def _use_layout(self, xmlid):
        view = self.env.ref(xmlid, raise_if_not_found=False)
        if not view:
            self.skipTest('%s not installed' % xmlid)
        self.env.company.external_report_layout_id = view

    def _setting(self, **vals):
        Setting = self.env['ncollection.move.print.setting']
        setting = Setting.search([('move_id', '=', self.move.id)]) or Setting.create({'move_id': self.move.id})
        setting.write(vals)
        return setting

    def _html(self):
        report = self.move._nc_print_report()
        html, _ = self.env['ir.actions.report'].with_context(**self.move._nc_print_context())._render_qweb_html(
            report.report_name, self.move.ids)
        return html.decode()

    @staticmethod
    def _hidden(html, cell):
        return bool(re.search(r'\[name="%s"\][^{]*\{\s*display:\s*none' % re.escape(cell), html))

    def test_unit_price_hide_show_default_under_every_layout(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout):
                self._use_layout(layout)
                self._setting(show_unit_price='hide')
                html = self._html()
                self.assertTrue(self._hidden(html, 'th_priceunit') and self._hidden(html, 'td_price_unit'), layout)
                self._setting(show_unit_price='show')
                self.assertFalse(self._hidden(self._html(), 'th_priceunit'), layout)
                self._setting(show_unit_price='default')
                self.assertFalse(self._hidden(self._html(), 'th_priceunit'), 'default inherits the template (shown)')

    def test_template_hides_and_document_show_overrides(self):
        kind = self.DocType._nc_kind_of(self.move)
        if not kind or 'nc_show_unit_price' not in kind._fields:
            self.skipTest('no Print Template column switch for unit price')
        kind.sudo().nc_show_unit_price = False
        for layout in ('web.external_layout_standard', 'ncollection_branding.external_layout_nc'):
            with self.subTest(layout=layout):
                self._use_layout(layout)
                self._setting(show_unit_price='default')
                self.assertTrue(self._hidden(self._html(), 'th_priceunit'), 'Default inherits the template: hidden')
                self._setting(show_unit_price='show')
                self.assertFalse(self._hidden(self._html(), 'th_priceunit'), 'explicit Show wins over the template')

    def test_every_other_option_reaches_odoo_s_layouts(self):
        for layout in ('web.external_layout_standard', 'web.external_layout_bubble', 'web.external_layout_folder'):
            with self.subTest(layout=layout):
                self._use_layout(layout)
                self._setting(title='PRINT-TITLE', header_text='PRINT-TAGLINE', footer_text='PRINT-FOOTER',
                              show_company_details='hide', show_customer_address='hide',
                              show_payment_reference='hide', show_quantity='hide', show_discount='hide',
                              show_taxes='hide', font='serif', font_size=11.0, text_color='#222222',
                              primary_color='#123456')
                html = self._html()
                self.assertIn('PRINT-TITLE', html)
                self.assertIn('PRINT-TAGLINE', html)
                self.assertIn('PRINT-FOOTER', html)
                self.assertNotIn('COMPANY-FOOTER', html, 'the document footer replaces the company footer')
                self.assertNotIn('1 Marina Walk', html, 'company address hidden')
                self.assertRegex(html, r'\.article \.address \{ display: none')
                self.assertRegex(html, r'payment_communication"\] \{ display: none')
                for cell in ('td_quantity', 'td_discount', 'td_taxes'):
                    self.assertTrue(self._hidden(html, cell), cell)
                self.assertIn('font-size: 11.0pt', html)
                self.assertIn('color: #222222', html)
                self.assertIn('#123456', html)
                self._setting(title=False, header_text=False, footer_text=False, show_company_details='default',
                              show_customer_address='default', show_payment_reference='default',
                              show_quantity='default', show_discount='default', show_taxes='default',
                              font='default', font_size=0, text_color=False, primary_color=False)
                html = self._html()
                self.assertIn('COMPANY-FOOTER', html)
                self.assertIn('1 Marina Walk', html)

    def test_another_document_is_never_affected(self):
        self._use_layout('web.external_layout_standard')
        self._setting(show_unit_price='hide', title='ONLY-THIS-ONE')
        other = self.move.copy()
        other.action_post()
        report = other._nc_print_report()
        html = self.env['ir.actions.report'].with_context(**other._nc_print_context())._render_qweb_html(
            report.report_name, other.ids)[0].decode()
        self.assertFalse(self._hidden(html, 'th_priceunit'))
        self.assertNotIn('ONLY-THIS-ONE', html)

    def test_odoo_layouts_print_unchanged_for_other_documents(self):
        """Another report on the same layouts (no Print Settings variable) renders exactly as before."""
        self._use_layout('web.external_layout_standard')
        # web (always installed) owns this report; the old 'base.' reference never resolved, so the test skipped
        report = self.env.ref('web.action_report_externalpreview')
        html = report._render_qweb_html(report.report_name, self.env.company.ids)[0].decode()
        self.assertIn('COMPANY-FOOTER', html)
