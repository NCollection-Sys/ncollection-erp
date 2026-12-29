# -*- coding: utf-8 -*-
"""The assistant is an application sold on its own: no panel, no data and no call to the model in a workspace
whose plan leaves it out, whatever is installed; everything in one whose plan (or own addition) names it."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

MODULE = 'ncollection_ai'


@tagged('post_install', '-at_install')
class TestAssistantLicensing(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(cls.env, 'ai_licence', groups='base.group_user,ncollection_core.group_role_accountant')

    def plan(self, allowed):
        Config = self.env['ncollection.workspace.config']
        Config.search([]).unlink()
        if allowed is not None:
            Config.create({'allowed_module_names': allowed})
        self.env.registry.clear_cache()

    def test_it_works_when_it_is_in_the_plan(self):
        for allowed in (None, 'account,%s' % MODULE):
            self.plan(allowed)
            self.assertTrue(self.env['ncollection.ai.assistant'].with_user(self.user).get_state()['enabled'])

    def test_left_out_of_the_plan(self):
        self.plan('account,crm')
        assistant = self.env['ncollection.ai.assistant'].with_user(self.user)
        self.assertEqual(assistant.get_state(), {'enabled': False})
        self.assertEqual(self.env['ncollection.ai.chat'].with_user(self.user).get_state(), {'enabled': False})
        with self.assertRaises(AccessError):
            assistant.ask(text='Hello')
        with self.assertRaises(AccessError):
            assistant.write_text('Rewrite', 'text')
        with self.assertRaises(AccessError):
            self.env['ncollection.ai.agent'].with_user(self.user).search([])
        with self.assertRaises(UserError):
            self.env['ncollection.ai.gateway']._signed('/v1/chat', b'{}')
        with self.assertRaisesRegex(UserError, 'plan'):
            self.env['ncollection.ai.gateway']._complete('anything')

    def test_no_tile_on_home(self):
        self.plan(None)
        apps = self.env['ir.ui.menu'].with_user(self.user).nc_tenant_apps()
        self.assertFalse([a for a in apps if a['xmlid'].startswith(MODULE)])

    def test_the_catalogue_offers_it(self):
        self.assertTrue(self.env['ir.module.module'].search([('name', '=', MODULE)]).application)
