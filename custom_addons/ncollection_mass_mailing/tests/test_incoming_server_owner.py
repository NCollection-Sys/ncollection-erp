# -*- coding: utf-8 -*-
"""A workspace Owner (no base.group_system) creates, edits and archives the workspace's incoming mail server
(Odoo's fetchmail.server) - the save switches Odoo's mail-fetch scheduled action, which used to refuse them - and
still never one on an internal host. DNS is patched: nothing leaves the test."""
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

PUBLIC = [(2, 1, 6, '', ('93.184.215.14', 0))]


@tagged('post_install', '-at_install')
class TestIncomingServerOwner(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from odoo.addons.ncollection_core.hooks import _sync_role_implications
        _sync_role_implications(cls.env)
        cls.owner = new_test_user(cls.env, login='in_owner',
                                  groups='base.group_user,ncollection_core.group_role_owner')

    def test_the_owner_saves_edits_and_archives_an_incoming_server(self):
        self.assertFalse(self.owner.has_group('base.group_system'))
        Fetch = self.env['fetchmail.server'].with_user(self.owner)
        with patch('odoo.addons.ncollection_core.models.module_settings.socket.getaddrinfo', return_value=PUBLIC):
            server = Fetch.create({'name': 'Owner inbox', 'server': 'imap.example.com', 'server_type': 'imap',
                                   'port': 993, 'is_ssl': True, 'user': 'inbox@example.com', 'password': 'x'})
            server.write({'port': 143, 'is_ssl': False})
        self.assertEqual((server.port, server.is_ssl, server.server_type), (143, False, 'imap'))
        server.write({'active': False})
        self.assertFalse(server.active)

    def test_an_internal_host_is_still_refused(self):
        with self.assertRaises(ValidationError):
            self.env['fetchmail.server'].with_user(self.owner).create(
                {'name': 'Internal', 'server': 'db', 'server_type': 'imap', 'user': 'u', 'password': 'p'})
