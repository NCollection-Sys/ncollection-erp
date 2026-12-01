# -*- coding: utf-8 -*-
"""Requirement 02: no inappropriate vendor identity on what users read.

* while System Branding is still the SHIPPED default (never configured, nothing pushed), the system user and what it
  writes take the workspace company's identity - never "NCollection Bot" or the vendor mark;
* once an identity is configured (the platform's, pushed), that identity wins;
* a bot name an administrator chose is never replaced;
* model descriptions carry no vendor prefix (they title the chatter's "<model> created" notices and e-mail headers);
* module-shipped e-mail bodies say the system's name, not the vendor's product.
"""
import re

from odoo.tests import TransactionCase, tagged

from odoo.addons.ncollection_branding.models.product_branding import DEFAULT_NAME, DEFAULT_SHORT_NAME
from odoo.addons.ncollection_branding.models.vendor_content import MAIL_RULES, _apply


@tagged('post_install', '-at_install')
class TestSystemIdentityContext(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Brand = self.env['ncollection.product.branding'].sudo()
        self.Content = self.env['ncollection.vendor.content']
        self.root = self.env.ref('base.partner_root').sudo()
        self.company = self.env['res.company'].sudo().search([('parent_id', '=', False)], order='id', limit=1)
        self.company.name = 'Gulf Dates Trading'
        record = self.Brand.search([], limit=1)
        record.with_context(nc_branding_internal=True).write({'name': DEFAULT_NAME, 'short_name': DEFAULT_SHORT_NAME})

    def test_unconfigured_system_speaks_as_the_workspace_company(self):
        identity = self.Content._nc_identity()
        self.assertEqual(identity['name'], 'Gulf Dates Trading')
        self.root.name = 'NCollection Bot'
        self.Content._nc_sync_bot()
        self.assertEqual(self.root.name, 'Gulf Dates Trading Bot')
        message = self.env['mail.message'].create({
            'author_id': self.root.id, 'body': '<p>OdooBot says hi from Odoo</p>', 'model': 'res.partner',
            'res_id': self.root.id, 'message_type': 'notification'})
        self.assertNotIn('NCollection', str(message.body))
        self.assertIn('Gulf Dates Trading', str(message.body))

    def test_a_configured_identity_wins_and_renames_the_bot_it_gave(self):
        self.root.name = 'Gulf Dates Trading Bot'
        record = self.Brand.search([], limit=1)
        record.with_context(nc_branding_internal=True).write({'name': 'Balance Cloud', 'short_name': 'Balance Cloud'})
        self.Content._nc_sync_bot()
        self.assertEqual(self.root.name, 'Balance Cloud Bot')

    def test_an_administrator_chosen_bot_name_is_kept(self):
        self.root.name = 'Our Helpdesk'
        self.Content._nc_sync_bot()
        self.assertEqual(self.root.name, 'Our Helpdesk')

    def test_no_model_description_carries_the_vendor_prefix(self):
        offenders = [name for name in self.env.registry
                     if (self.env[name]._description or '').startswith('NCollection')]
        self.assertFalse(offenders, offenders)

    def test_module_mail_bodies_name_the_system_not_the_vendor(self):
        body = '<p>Your NCollection workspace is ready. Thanks for choosing NCollection ERP. ' \
               '<a href="https://ncollection.com">site</a> ncollection.tenant</p>'
        new = _apply(MAIL_RULES, body)
        self.assertFalse(re.search(r'\bNCollection\b', new), new)
        self.assertIn('https://ncollection.com', new, 'URLs are never touched')
        self.assertIn('ncollection.tenant', new, 'technical names are never touched')

    def test_a_bot_name_carrying_the_vendor_name_is_replaced(self):
        self.root.name = 'NCollection Assistant'
        self.Content._nc_sync_bot()
        self.assertNotIn('NCollection', self.root.name)
