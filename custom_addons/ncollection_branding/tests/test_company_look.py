# -*- coding: utf-8 -*-
"""Company > Appearance: the look of the top bar and the system's colours, per company."""
import re

from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import file_open

LOOK_FIELDS = ('nc_bar_background', 'nc_bar_height', 'nc_bar_shape', 'nc_bar_marker', 'nc_bar_menu', 'nc_page_color',
               'nc_accent_surfaces')


@tagged('post_install', '-at_install')
class TestCompanyLook(TransactionCase):

    def setUp(self):
        super().setUp()
        self.company = self.env['res.company'].create({'name': 'Look'})

    def test_a_company_nobody_touched_has_the_navy_bar_and_nothing_else(self):
        self.assertEqual(self.company.nc_bar_style, 'navy')
        self.assertFalse(any(self.company[name] for name in LOOK_FIELDS))
        self.assertEqual(self.company._nc_look_attributes(), {'data-navbar-style': 'navy'})

    def test_each_look_and_option_is_an_attribute(self):
        for style in ('navy', 'white', 'card'):
            self.company.nc_bar_style = style
            self.assertEqual(self.company._nc_look_attributes()['data-navbar-style'], style)
            self.assertEqual('data-nc-page' in self.company._nc_look_attributes(), style == 'card')
        self.company.write({'nc_bar_height': 'tall', 'nc_bar_shape': 'pill', 'nc_bar_marker': 'underline',
                            'nc_bar_menu': 'joined', 'nc_accent_surfaces': True})
        look = self.company._nc_look_attributes()
        self.assertEqual((look['data-nc-bar-height'], look['data-nc-bar-shape'], look['data-nc-bar-marker'],
                          look['data-nc-bar-menu'], look['data-nc-surfaces']),
                         ('tall', 'pill', 'underline', 'joined', 'accent'))

    def test_colours_and_the_empty_ones(self):
        self.company.write({'nc_bar_background': '#FFE08A', 'nc_page_color': '#0F766E'})
        look = self.company._nc_look_attributes()
        self.assertEqual(look['style'], '--nc-bar-own: #FFE08A; --nc-page-own: #0F766E;')
        self.assertNotIn('data-nc-buttons', look)
        self.company.write({'nc_bar_background': False, 'nc_page_color': False, 'nc_secondary_color': False,
                            'nc_primary_color': '#7A1F3D'})
        look = self.company._nc_look_attributes()
        self.assertEqual(look['data-nc-buttons'], 'accent')
        self.assertEqual(look['style'], '--nc-color-secondary: #7A1F3D;')

    def test_the_mark_beside_a_name(self):
        """--nc-mark: the company's own second colour, nothing (saffron) by default, the text's colour on orange."""
        cases = (('#0D7FA5', '#0D7FA5', None), ('#8A1538', False, None), ('#8A1538', '#8A1538', None),
                 ('#1E7B4F', '#C0392B', '#C0392B'), ('#F2A03C', False, 'currentColor'))
        for accent, second, mark in cases:
            self.company.write({'nc_primary_color': accent, 'nc_secondary_color': second})
            style = self.company._nc_look_attributes().get('style', '')
            found = re.search(r'--nc-mark: ([^;]+);', style)
            self.assertEqual(found and found.group(1), mark, (accent, second))

    def test_only_a_plain_colour_is_ever_stored(self):
        for name in ('nc_bar_background', 'nc_page_color'):
            for value in ('red', '#fff', '#12345', '#123456;}', 'url(x)'):
                with self.assertRaises(ValidationError):
                    self.company[name] = value
        with self.assertRaises(ValueError):
            self.company.nc_bar_style = 'x" onload="'

    def test_the_two_sides_of_the_look_use_the_same_names(self):
        """look.js (the preview) and _nc_look_attributes (the page) must describe the same thing."""
        self.company.write({
            'nc_bar_style': 'card', 'nc_bar_background': '#112233', 'nc_secondary_color': False,
            'nc_page_color': '#445566', 'nc_bar_height': 'tall', 'nc_bar_shape': 'pill', 'nc_bar_marker': 'pill',
            'nc_bar_menu': 'joined', 'nc_accent_surfaces': True})
        look = self.company._nc_look_attributes()
        with file_open('ncollection_branding/static/src/appearance/look.js') as handle:
            script = handle.read()
        self.assertEqual(set(re.findall(r'"(data-[a-z-]+)"', script)), set(look) - {'style'})
        self.assertLessEqual(set(re.findall(r'(--[a-z-]+):', look['style'])),
                             set(re.findall(r'"(--[a-z-]+)"', script)))
        with file_open('ncollection_branding/static/src/scss/top_bar.scss') as handle:
            sheet = handle.read()
        for style in ('white', 'card'):
            self.assertIn('[data-navbar-style="%s"]' % style, sheet)


@tagged('post_install', '-at_install')
class TestLookInPages(HttpCase):

    def test_the_web_client_carries_the_look_and_the_sign_in_page_does_not(self):
        self.env.company.write({'nc_bar_style': 'white', 'nc_bar_background': '#FFE08A'})
        login = self.url_open('/web/login').text
        self.assertNotIn('data-navbar-style', login)
        self.assertNotIn('--nc-bar-own', login)
        self.authenticate('admin', 'admin')
        root = re.search(r'<html[^>]*>', self.url_open('/odoo').text).group(0)
        self.assertIn('data-navbar-style="white"', root)
        self.assertIn('--nc-bar-own: #FFE08A;', root)

    def test_the_look_is_in_the_backend_stylesheet_only(self):
        for bundle, present in (('web.assets_backend', True), ('web.assets_frontend', False),
                                ('web.report_assets_common', False)):
            css = self.env['ir.qweb']._get_asset_bundle(bundle, js=False).css().raw.decode()
            self.assertEqual('data-navbar-style' in css, present, bundle)
