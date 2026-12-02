# -*- coding: utf-8 -*-
"""Requirement 02 (system identity) and Requirement 03 (All App Settings for workspace administrators)."""
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestElevenSettings(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env['res.users'].create({
            'name': 'Eleven Owner', 'login': 'eleven_owner', 'email': 'eleven.owner@ex.test',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id,
                                  cls.env.ref('ncollection_core.group_role_owner').id])]})

    def test_owner_is_a_delegated_admin_not_system(self):
        self.assertFalse(self.owner.has_group('base.group_system'))
        self.assertTrue(self.owner.has_group('ncollection_core.group_tenant_admin'))

    def test_owner_opens_and_saves_settings_but_not_app_switches(self):
        Settings = self.env['res.config.settings'].with_user(self.owner)
        values = Settings.default_get(list(Settings._fields))
        self.assertIn('module_base_import', values)          # Odoo's own settings, every installed app
        Settings.create({}).execute()                        # an unchanged save works
        switch = next(n for n in Settings._fields if n.startswith('module_'))
        with self.assertRaises(UserError):
            Settings.create({switch: not values.get(switch)})

    def test_owner_mail_server_only_on_a_public_host(self):
        Server = self.env['ir.mail_server'].with_user(self.owner)
        for host in ('db', 'localhost', '127.0.0.1', '10.1.2.3', 'mail.internal'):
            with self.assertRaises(ValidationError):
                Server.create({'name': 'x', 'smtp_host': host})


@tagged('post_install', '-at_install')
class TestElevenIdentity(TransactionCase):

    def test_default_short_name_never_beats_a_configured_system_name(self):
        Brand = self.env['ncollection.product.branding'].sudo()
        record = Brand._nc_record() if hasattr(Brand, '_nc_record') else Brand.search([], limit=1)
        record.write({'name': 'Atlas Core', 'short_name': 'NCollection'})
        self.assertEqual(Brand.nc_brand()['short_name'], 'Atlas Core')
        record.write({'short_name': 'Atlas'})
        self.assertEqual(Brand.nc_brand()['short_name'], 'Atlas')
