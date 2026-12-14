# -*- coding: utf-8 -*-
"""N01: the Home tile (and the sidebar) show the SYSTEM's icon from System Branding, never the packaged NC mark."""
import base64
import io

from PIL import Image

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open
from odoo.tools import image as image_tools


@tagged('post_install', '-at_install')
class TestSystemAppIcon(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Brand = self.env['ncollection.product.branding'].sudo()
        self.brand = self.Brand.search([], limit=1) or self.Brand.create({'name': 'Atlas Core'})
        self.brand.write({'name': 'Atlas Core', 'logo': False, 'favicon': False, 'primary_color': '#123456'})
        with file_open('ncollection_branding/static/src/img/logo.png', 'rb') as handle:
            self.packaged = image_tools.image_process(handle.read(), size=(192, 192), expand=True,
                                                      output_format='PNG')

    def test_home_menu_icon_comes_from_system_branding(self):
        menus = self.env['ir.ui.menu'].load_web_menus(False)
        # the Component Library is ncollection_branding's own app (Home is in ncollection_core, not a dependency)
        home = next(m for m in menus.values() if m.get('xmlid') == 'ncollection_branding.menu_component_playground')
        self.assertTrue(home['webIconData'].startswith('/ncollection/brand/app-icon/192?v='))

    def test_no_configured_image_gives_a_brand_monogram_not_the_nc_file(self):
        raw = self.Brand._nc_app_icon(192)
        self.assertNotEqual(raw, self.packaged)
        image = Image.open(io.BytesIO(raw)).convert('RGBA')
        self.assertEqual(image.size, (192, 192))
        self.assertEqual(image.getpixel((40, 20))[:3], (0x12, 0x34, 0x56), "the system's own primary colour")

    def test_configured_logo_wins(self):
        buf = io.BytesIO()
        Image.new('RGB', (64, 64), (200, 10, 10)).save(buf, format='PNG')
        self.brand.write({'logo': base64.b64encode(buf.getvalue())})
        image = Image.open(io.BytesIO(self.Brand._nc_app_icon(192))).convert('RGBA')
        self.assertEqual(image.getpixel((96, 96))[:3], (200, 10, 10))

    def test_tenant_logo_wins_inside_a_tenant(self):
        """Directive five, R02: inside a tenant the workspace tile carries the tenant company's own logo."""
        from unittest.mock import patch
        Menu = type(self.env['ir.ui.menu'])
        buf = io.BytesIO()
        Image.new('RGB', (64, 64), (10, 200, 10)).save(buf, format='PNG')
        self.env.company.sudo().logo = base64.b64encode(buf.getvalue())
        xmlid = 'ncollection_branding.menu_component_playground'
        with patch.object(Menu, '_nc_is_platform_database', lambda self: False):      # a tenant database
            menus = self.env['ir.ui.menu'].load_web_menus(False)
            tile = next(m for m in menus.values() if m.get('xmlid') == xmlid)
            self.assertTrue(tile['webIconData'].startswith('/web/image/res.company/%d/logo' % self.env.company.id))
        with patch.object(Menu, '_nc_is_platform_database', lambda self: True):       # the platform: the product's
            self.assertIsNone(self.env['ir.ui.menu']._nc_tenant_app_icon_url())
