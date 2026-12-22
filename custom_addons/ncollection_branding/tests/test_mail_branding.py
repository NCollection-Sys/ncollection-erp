# -*- coding: utf-8 -*-
"""Branded transactional email layout (P1-T18).

Asserts the two shared QWeb layouts every transactional email renders
through carry NCollection branding and zero Odoo references. Because
password reset / invitation / SO / invoice / PO all wrap in one of these
two layouts, branding them here brands all of them.
"""

from odoo.tests import TransactionCase, tagged

LAYOUTS = ['mail.mail_notification_layout', 'mail.mail_notification_light']


@tagged("post_install", "-at_install")
class TestMailBranding(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.ref('base.main_company')
        cls.partner = cls.env['res.partner'].create({
            'name': 'Test Customer', 'email': 'cust@example.com',
        })
        cls.message = cls.env['mail.message'].create({
            'model': 'res.partner', 'res_id': cls.partner.id,
            'body': '<p>Your document is ready.</p>',
            'message_type': 'notification', 'subject': 'Test',
        })

    def _render(self, template):
        html = self.env['ir.qweb']._render(template, {
            'message': self.message,
            'company': self.company,
            'record_name': 'Test Document',
            'record': self.partner,
            'model_description': 'Document',
            'subtitles': ['Test'],
            'show_footer': True,
            'email_notification_force_footer': True,
        })
        return str(html)

    def test_layouts_have_no_odoo_reference(self):
        for template in LAYOUTS:
            html = self._render(template).lower()
            self.assertNotIn('odoo.com', html, f"{template} still links odoo.com")
            self.assertNotIn(
                'www.odoo', html, f"{template} still references odoo",
            )

    def test_layouts_are_ncollection_branded(self):
        for template in LAYOUTS:
            html = self._render(template)
            self.assertIn('NCollection ERP', html, f"{template} missing NCollection footer")

    def test_layouts_embed_the_companys_own_logo_inline(self):
        """REQ-004: the sending company's custom logo, embedded (no remote fetch), never the packaged NC mark."""
        import base64
        png = base64.b64encode(bytes.fromhex(
            '89504e470d0a1a0a0000000d4948445200000001000000010806000000'
            '1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082'))
        self.company.logo = png
        for template in LAYOUTS:
            html = self._render(template)
            self.assertIn('data:image/png;base64,' + png.decode()[:40], html, template)
            self.assertIn('alt="%s"' % self.company.name, html, template)
            self.assertNotIn('/logo.png', html, "no remote logo fetch from the workspace host")

    def test_no_packaged_ncollection_logo_without_a_configured_one(self):
        """REQ-004: a company with Odoo's default logo on a platform with no configured system logo gets NO image
        (the name stays as text), never the hard-coded NCollection PNG."""
        self.env['ncollection.product.branding'].sudo().search([]).write({'logo': False})
        self.company.logo = False
        logo = self.company._nc_mail_logo()
        if self.company.uses_default_logo or not self.company.logo:
            self.assertFalse(logo['src'])
        html = self._render('mail.mail_notification_layout')
        self.assertNotIn('iVBORw0KGgoAAAANSUhEUgAAAeAAAAB4CAYAAAAqliEPAAAYk0lEQVR4nO3', html)

    def test_layouts_render_company_footer(self):
        self.company.write({'email': 'office@company.example', 'website': 'https://company.example'})
        html = self._render('mail.mail_notification_layout')
        self.assertIn(self.company.name, html)
        self.assertIn(self.company.email, html)
        self.assertIn(self.company.website, html)

    def test_branded_layout_templates_installed(self):
        for xmlid in (
            'ncollection_branding.mail_notification_layout_branded',
            'ncollection_branding.mail_notification_light_branded',
            'ncollection_branding.nc_email_logo_header',
        ):
            self.assertTrue(
                self.env.ref(xmlid, raise_if_not_found=False),
                f"{xmlid} must exist",
            )

    def test_company_email_accent_colors_set(self):
        self.assertEqual(self.company.email_secondary_color, '#1F5F8F')
