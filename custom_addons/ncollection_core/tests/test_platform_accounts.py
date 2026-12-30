# -*- coding: utf-8 -*-
"""The accounts that connect a workspace to the platform cannot be switched off from inside it.

Production, 2026-12-29: an Owner archived the licence sync account from a user picker (its list offers Deactivate).
Every sync after that answered 401 and an application the platform had just licensed never appeared."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

OWNER = 'base.group_user,ncollection_core.group_role_owner'


@tagged('post_install', '-at_install')
class TestPlatformAccounts(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='pa_owner', groups=OWNER)
        cls.system = new_test_user(cls.env, login='pa_system', groups='base.group_system')
        cls.person = new_test_user(cls.env, login='pa_person', groups='base.group_user')
        cls.sync = cls.env['ncollection.config.sync.key']._service_user(create=True)
        cls.scheduler = cls.env.ref('ncollection_core.user_cron_service')
        cls.proxy = new_test_user(cls.env, login='pa_proxy', groups='base.group_user')
        cls.proxy.with_user(1).nc_platform_proxy = True

    def test_the_button_of_the_user_list_refuses_a_platform_account(self):
        for account in (self.sync, self.scheduler, self.proxy):
            with self.subTest(account=account.login), self.assertRaisesRegex(AccessError, 'belongs to the system'):
                account.with_user(self.owner).action_ncollection_deactivate()
            self.assertTrue(account.active)

    def test_no_other_way_in_archives_renames_or_deletes_one(self):
        for actor in (self.owner, self.system):
            account = self.sync.with_user(actor)
            for change in (lambda: account.write({'active': False}),
                           lambda: account.sudo().write({'active': False}),
                           lambda: account.sudo().action_archive(),
                           lambda: account.sudo().write({'login': 'free.to.archive'}),
                           lambda: (self.person | self.sync).with_user(actor).sudo().write({'active': False})):
                with self.assertRaises(AccessError):
                    change()
            with self.assertRaises(AccessError), mute_logger('odoo.sql_db'):
                account.sudo().unlink()
        self.assertTrue(self.sync.active)
        self.assertTrue(self.person.active, "the whole call is refused, not half of it")

    def test_an_inactive_service_account_is_not_switched_on_from_the_workspace(self):
        self.sync.with_user(1).active = False
        with self.assertRaises(AccessError):
            self.sync.with_user(self.owner).sudo().write({'active': True})

    def test_the_platform_and_harmless_writes_still_pass(self):
        self.sync.with_user(self.system).sudo().write({'active': True, 'lang': 'en_US'})   # nothing protected changes
        self.sync.with_user(1).write({'active': False})
        self.sync.with_user(1).write({'active': True})
        self.assertTrue(self.sync.active)

    def test_the_owner_still_deactivates_people(self):
        self.person.with_user(self.owner).action_ncollection_deactivate()
        self.assertFalse(self.person.active)
