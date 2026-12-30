# -*- coding: utf-8 -*-
"""R17: with Email Marketing installed, every General Settings > Emails control is rendered ONCE, inside Email
Marketing > Settings; General Settings keeps a single link. The settings still save into the same stores."""
from lxml import etree

from odoo.tests import TransactionCase, tagged

MOVED = ('external_email_server_default', 'alias_domain_id', 'module_google_gmail', 'module_microsoft_outlook',
         'digest_emails', 'restrict_template_rendering')


@tagged('post_install', '-at_install')
class TestEmailSettingsUnified(TransactionCase):

    def _arch(self):
        view = self.env['res.config.settings'].get_views([(False, 'form')])['views']['form']
        return etree.fromstring(view['arch'])

    def test_each_email_control_is_rendered_once_in_email_marketing(self):
        arch = self._arch()
        app = arch.xpath("//app[@name='mass_mailing']")[0]
        for name in MOVED:
            if not arch.xpath("//field[@name='%s']" % name) and name.startswith('module_'):
                continue        # an optional module toggle a lighter install does not offer
            self.assertEqual(len(arch.xpath("//field[@name='%s']" % name)), 1, '%s rendered twice' % name)
            self.assertEqual(len(app.xpath(".//field[@name='%s']" % name)), 1, '%s not in Email Marketing' % name)

    def test_general_settings_keeps_one_link_and_no_second_server_buttons(self):
        arch = self._arch()
        emails = arch.xpath("//block[@id='emails']")[0]
        # Odoo's Events puts its Google Maps key into this block: not an e-mail setting
        edits = [f.get('name') for f in emails.xpath('.//field') if 'google_maps' not in f.get('name')]
        self.assertFalse(edits, 'General Settings > Emails still edits a value')
        self.assertTrue(emails.xpath(".//setting[@id='nc_email_settings_moved']//button"))
        outgoing = "//button[@name='%d']" % self.env.ref('base.action_ir_mail_server_list').id
        self.assertEqual(len(arch.xpath(outgoing)), 1, 'more than one Outgoing Mail Servers entry point')

    def test_values_still_save_to_the_same_store(self):
        settings = self.env['res.config.settings'].create({'restrict_template_rendering': True,
                                                           'external_email_server_default': True})
        settings.execute()
        params = self.env['ir.config_parameter'].sudo()
        self.assertTrue(params.get_param('mail.restrict.template.rendering'))
        self.assertTrue(params.get_param('base_setup.default_external_email_server'))
