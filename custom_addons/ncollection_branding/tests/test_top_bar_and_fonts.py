# -*- coding: utf-8 -*-
"""The navy top bar follows ONE colour, and Arabic is Noto Kufi Arabic on screens and in documents."""
import re

from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import file_open, file_path

from ..models.dashboard_pdf import _font_faces

FONTS = 'ncollection_branding/static/fonts/'


@tagged('post_install', '-at_install')
class TestBarColor(TransactionCase):

    def test_an_untouched_company_follows_system_branding(self):
        company = self.env['res.company'].create({'name': 'Bar'})
        self.assertEqual(company.nc_primary_color, '#1F5F8F')
        brand = self.env['ncollection.product.branding'].sudo().search([], limit=1)
        brand.primary_color = '#7A1F3D'
        self.assertEqual(company._nc_bar_color(), '#7A1F3D')

    def test_a_company_that_chose_its_colour_keeps_it(self):
        company = self.env['res.company'].create({'name': 'Bar', 'nc_primary_color': '#1F5F3F'})
        self.assertEqual(company._nc_bar_color(), '#1F5F3F')
        company.nc_primary_color = False
        self.assertRegex(company._nc_bar_color(), r'^#[0-9A-Fa-f]{6}$')


@tagged('post_install', '-at_install')
class TestBarAndFontsInPage(HttpCase):

    def test_the_colour_is_printed_once_and_the_bundles_hold_the_fonts(self):
        self.authenticate('admin', 'admin')
        page = self.url_open('/odoo').text
        self.assertEqual(len(re.findall(r'--brand:', page)), 1)
        self.assertIn('--brand: %s;' % self.env.company._nc_bar_color(), page)
        for bundle in ('web.assets_backend', 'web.assets_frontend', 'web.report_assets_common'):
            css = self.env['ir.qweb']._get_asset_bundle(bundle, js=False).css().raw.decode()
            printed = 'report' in bundle
            self.assertIn('nc-document' if printed else 'noto-kufi-arabic', css, bundle)
            pair = 'NC Document' if printed else 'Jakarta[^;]*Noto Kufi Arabic'
            stack = r'(?:--body-font-family|--font-sans-serif|body)\s*[:{][^;]*' + pair
            body = re.search(stack, css)
            self.assertTrue(body, bundle)
        backend = self.env['ir.qweb']._get_asset_bundle('web.assets_backend', js=False).css().raw.decode()
        self.assertRegex(backend, r'--nc-bar-navy:\s*color-mix')
        self.assertRegex(backend, r'--o-navbar-height:\s*50px')


@tagged('post_install', '-at_install')
class TestKufiInDocuments(TransactionCase):

    def test_the_pdf_cuts_exist_and_are_truetype(self):
        for cut in ('regular', 'bold'):
            with file_open('%snc-document-%s.ttf' % (FONTS, cut), 'rb') as handle:
                self.assertEqual(handle.read(4), b'\x00\x01\x00\x00')
        self.assertTrue(file_path(FONTS + 'OFL.txt'))
        self.assertEqual(_font_faces().count('@font-face'), 2)

    def test_the_pair_comes_first_in_odoo_layouts(self):
        """The PDF engine draws Arabic only with the first family of a stack."""
        def style():
            return str(self.env['ir.qweb']._render('web.styles_company_report', {'company_ids': self.env.company}))
        self.env.company.font = False
        self.assertRegex(style(), r"font-family:\s*'NC Document', Lato;")
        self.env.company.font = 'Roboto'
        self.assertRegex(style(), r"font-family:\s*Roboto;")
        self.assertRegex(style(), r'\[dir="rtl"\] \.o_company_\d+_layout[^{]*\{ font-family: \'NC Document\', Roboto')

    def test_the_document_font_has_no_layout_tables(self):
        """The PDF engine draws a wrong alef from this font's GSUB; without it, it uses the presentation forms."""
        for cut in ('regular', 'bold'):
            with file_open('%snc-document-%s.ttf' % (FONTS, cut), 'rb') as handle:
                data = handle.read()
            count = int.from_bytes(data[4:6], 'big')
            tables = {data[12 + 16 * index:16 + 16 * index] for index in range(count)}
            self.assertIn(b'glyf', tables)
            self.assertFalse(tables & {b'GSUB', b'GPOS'}, cut)
