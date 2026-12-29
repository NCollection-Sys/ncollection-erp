# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import WhatsappCase


@tagged('post_install', '-at_install')
class TestAccess(WhatsappCase):

    def plan(self, allowed):
        Config = self.env['ncollection.workspace.config']
        Config.search([]).unlink()
        Config.create({'allowed_module_names': allowed})
        self.env.registry.clear_cache()

    def test_left_out_of_the_plan(self):
        self.plan('crm,hr,contacts')
        with self.assertRaises(AccessError):
            self.compose(self.customer)
        with self.assertRaises(AccessError):
            self.env['ncollection.whatsapp.composer']._nc_send(self.template, [(self.customer, (self.number,) * 3)])
        self.assertFalse(self.customer.with_user(self.seller)._nc_wa_offered())
        menus = self.env['ir.ui.menu'].with_user(self.boss).load_menus(False)
        self.assertNotIn(self.env.ref('ncollection_whatsapp.menu_root').id, menus)
        self.plan('crm,hr,contacts,ncollection_whatsapp')
        self.assertTrue(self.customer.with_user(self.seller)._nc_wa_offered())

    def test_the_secrets_are_never_given_back(self):
        account = self.env['ncollection.whatsapp.account'].with_user(self.boss).create({
            'name': 'Live', 'mode': 'live', 'app_uid': '1', 'phone_uid': '2', 'account_uid': '3',
            'access_token': 'TOKEN-X', 'app_secret': 'SECRET-X'})
        account.invalidate_recordset()
        shown = str(account.read())
        self.assertNotIn('TOKEN-X', shown)
        self.assertNotIn('SECRET-X', shown)
        self.assertTrue(account.has_access_token and account.has_app_secret)
        for user in (self.boss, self.env.ref('base.user_admin')):
            with self.assertRaises(AccessError):
                self.env['ncollection.whatsapp.secret'].with_user(user).search([]).read()
        self.assertNotIn('TOKEN-X', str(account.message_ids.mapped('body')))

    def test_who_may_configure(self):
        for user in (self.seller, self.other):
            with self.assertRaises(AccessError):
                self.account.with_user(user).write({'name': 'x'})
            with self.assertRaises(AccessError):
                self.template.with_user(user).write({'name': 'x'})
            with self.assertRaises(AccessError):
                self.env['ncollection.whatsapp.message'].with_user(user).search([])
        with self.assertRaises(AccessError):
            self.send().with_user(self.boss).write({'state': 'sent'})

    def test_a_document_one_cannot_read(self):
        secret = self.env['res.partner'].create({'name': 'Hidden', 'phone': '+971501112233'})
        self.env['ir.rule'].create({
            'name': 'hide', 'model_id': self.env['ir.model']._get_id('res.partner'),
            'domain_force': "[('id', '!=', %d)]" % secret.id, 'groups': [(6, 0, self.env.ref('base.group_user').ids)]})
        with self.assertRaises(AccessError):
            self.compose(secret).action_send()
