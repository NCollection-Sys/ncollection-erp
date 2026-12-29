# -*- coding: utf-8 -*-
"""A company with no logo of its own shows the SYSTEM's, on every surface; the vendor's mark is never served."""
import base64
import io

from PIL import Image

from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import file_open, is_html_empty


def _png(color):
    buffer = io.BytesIO()
    Image.new('RGB', (40, 20), color).save(buffer, 'PNG')
    return buffer.getvalue()


SYSTEM, OWN = _png((10, 90, 60)), _png((200, 30, 30))


def _vendor_marks():
    marks = []
    for path in ('base/static/img/res_company_logo.png', 'web/static/img/logo.png', 'web/static/img/nologo.png'):
        with file_open(path, 'rb') as handle:
            marks.append(handle.read())
    return marks


@tagged('post_install', '-at_install')
class TestCompanyLogo(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.brand = cls.env['ncollection.product.branding'].sudo()._nc_record()
        cls.brand.logo = base64.b64encode(SYSTEM)
        cls.company = cls.env['res.company'].create({'name': 'No Logo Trading'})

    def test_a_new_company_is_born_without_the_vendors_picture(self):
        self.assertFalse(self.company.logo)
        self.assertFalse(self.company._nc_has_own_logo())

    def test_printed_letterhead_own_then_system_then_none(self):
        self.assertEqual(base64.b64decode(self.company._nc_letterhead_logo()), SYSTEM)
        self.company.logo = base64.b64encode(OWN)
        self.assertEqual(base64.b64decode(self.company._nc_letterhead_logo()), base64.b64decode(self.company.logo))
        self.assertNotEqual(base64.b64decode(self.company._nc_letterhead_logo()), SYSTEM)
        self.company.logo = False
        self.brand.logo = False
        self.assertFalse(self.company._nc_letterhead_logo(), 'a system never given a logo prints no packaged mark')

    def test_the_vendors_default_counts_as_no_logo(self):
        self.company.logo = base64.b64encode(_vendor_marks()[0])
        self.assertEqual(base64.b64decode(self.company._nc_letterhead_logo()), SYSTEM)

    def test_every_letterhead_prints_the_rule(self):
        mark = base64.b64encode(SYSTEM).decode()
        for layout in ('striped', 'boxed', 'bold', 'standard', 'folder', 'wave', 'bubble'):
            with self.subTest(layout=layout):
                values = {'company': self.company, 'o': False, 'report_type': 'pdf', 'is_html_empty': is_html_empty}
                html = str(self.env['ir.qweb']._render('web.external_layout_%s' % layout, values))
                self.assertIn(mark, html)

    def test_shipped_emails_lose_the_vendors_purple(self):
        template = self.env.ref('auth_signup.set_password_email')
        template.body_html = '<p style="color:#875A7B">x</p>'
        self.env['ncollection.vendor.content']._nc_unbrand()
        self.assertNotIn('#875A7B', str(template.body_html))
        self.assertNotEqual((self.company.email_secondary_color or '').upper(), '#875A7B')


@tagged('post_install', '-at_install')
class TestCompanyLogoRoutes(HttpCase):

    def test_public_addresses(self):
        brand = self.env['ncollection.product.branding'].sudo()._nc_record()
        brand.logo = base64.b64encode(SYSTEM)
        bare = self.env['res.company'].create({'name': 'No Logo Trading'})
        own = self.env['res.company'].create({'name': 'Own Logo Trading', 'logo': base64.b64encode(OWN)})
        for path in ('/logo.png?company=%d', '/logo?company=%d', '/web/binary/company_logo?company=%d'):
            with self.subTest(path=path):
                self.assertEqual(self.url_open(path % bare.id).content, SYSTEM)
                self.assertNotIn(self.url_open(path % own.id).content, [SYSTEM, *_vendor_marks()])
        for bad in ('/logo.png?company=999999', '/logo.png?company=x', '/logo.png'):
            response = self.url_open(bad)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(response.content, _vendor_marks(), bad)

    def test_web_image_of_a_company(self):
        self.env['ncollection.product.branding'].sudo()._nc_record().logo = base64.b64encode(SYSTEM)
        company = self.env['res.company'].create({'name': 'No Logo Trading'})
        self.env.ref('base.user_admin').company_ids += company
        self.authenticate('admin', 'admin')
        self.assertEqual(self.url_open('/web/image/res.company/%d/logo' % company.id).content, SYSTEM)

    def test_no_vendor_purple_in_the_web_client(self):
        bundle = self.env['ir.qweb']._get_asset_bundle('web.assets_backend', css=True, js=False)
        css = bundle.css().raw.decode().lower()
        self.assertIn('--primary: #0d7fa5', css, 'the framework compiles its accent from the system colour')
        self.assertNotIn('--primary: #71639e', css)
