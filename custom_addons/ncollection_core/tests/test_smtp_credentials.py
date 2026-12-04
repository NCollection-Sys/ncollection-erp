# -*- coding: utf-8 -*-
"""R01 (release twelve): a workspace Owner (not base.group_system) sees and saves the SMTP Username / Password of the
workspace's own outgoing servers; a plain user can neither read the server nor its credentials."""
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestSmtpCredentials(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from ..hooks import _sync_role_implications
        _sync_role_implications(cls.env)
        cls.owner = new_test_user(cls.env, login='smtp_owner',
                                  groups='base.group_user,ncollection_core.group_role_owner')
        cls.clerk = new_test_user(cls.env, login='smtp_clerk', groups='base.group_user')

    def test_owner_form_has_username_and_password_inputs(self):
        self.assertFalse(self.owner.has_group('base.group_system'))
        arch = self.env['ir.mail_server'].with_user(self.owner).get_view(view_type='form')['arch']
        names = set(etree.fromstring(arch).xpath('//field/@name'))
        self.assertIn('smtp_user', names)
        self.assertIn('nc_smtp_pass_input', names, 'a password input')
        self.assertNotIn('smtp_pass', names, 'the stored password is never sent to the Owner')

    def test_a_system_administrator_sees_one_password_field(self):
        """R17: a user who is both system administrator and workspace administrator saw TWO Password fields
        (Odoo's own and the write-only one). The system administrator keeps Odoo's own field only."""
        admin = new_test_user(self.env, login='smtp_sysadmin',
                              groups='base.group_user,base.group_system,ncollection_core.group_tenant_admin')
        arch = self.env['ir.mail_server'].with_user(admin).get_view(view_type='form')['arch']
        names = etree.fromstring(arch).xpath('//field/@name')
        self.assertEqual(names.count('smtp_pass'), 1)
        self.assertNotIn('nc_smtp_pass_input', names)

    @patch('odoo.addons.ncollection_core.models.module_settings.check_public_host', lambda env, host: None)
    def test_owner_saves_credentials_but_cannot_read_the_password_back(self):
        server = self.env['ir.mail_server'].with_user(self.owner).create({
            'name': 'Tenant SMTP', 'smtp_host': 'smtp.example.com', 'smtp_port': 587,
            'smtp_encryption': 'starttls', 'smtp_authentication': 'login',
            'smtp_user': 'sender@example.com', 'nc_smtp_pass_input': 'test-secret'})
        server.invalidate_recordset()
        self.assertEqual(server.smtp_user, 'sender@example.com')
        self.assertEqual(server.sudo().smtp_pass, 'test-secret', 'stored')
        self.assertTrue(server.nc_smtp_pass_set)
        self.assertFalse(server.nc_smtp_pass_input, 'never read back')
        with self.assertRaises(AccessError):
            server.read(['smtp_pass'])
        server.write({'nc_smtp_pass_input': 'rotated'})
        self.assertEqual(server.sudo().smtp_pass, 'rotated')

    def test_plain_user_cannot_read_credentials(self):
        server = self.env['ir.mail_server'].create({'name': 'X', 'smtp_host': 'smtp.example.com',
                                                    'smtp_user': 'u', 'smtp_pass': 'p'})
        with self.assertRaises(AccessError):
            server.with_user(self.clerk).read(['smtp_pass'])
