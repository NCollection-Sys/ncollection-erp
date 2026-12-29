# -*- coding: utf-8 -*-
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import WhatsappCase


@tagged('post_install', '-at_install')
class TestTemplate(WhatsappCase):

    def test_ready_templates(self):
        ready = self.env['ncollection.whatsapp.template'].with_context(active_test=False).search(
            [('ready_key', '=', 'contact_message')])
        self.assertEqual(set(ready.mapped('lang_code')), {'en_US', 'ar'})
        for template in self.env['ncollection.whatsapp.template'].search([('ready_key', '!=', False)]):
            self.assertFalse(template.variable_ids.filtered(lambda v: v.field_type == 'field' and not v.field_name))
            self.assertTrue(template.preview_html)

    def test_a_ready_template_that_was_deleted_stays_away(self):
        domain = [('ready_key', '=', 'contact_message')]
        self.env['ncollection.whatsapp.template'].search(domain).unlink()
        self.env['ncollection.whatsapp.template']._nc_create_ready()
        self.assertFalse(self.env['ncollection.whatsapp.template'].search(domain))

    def test_an_approved_text_cannot_be_changed(self):
        with self.assertRaises(UserError):
            self.template.with_user(self.boss).body = 'Something else'
        self.template.action_reset_to_draft()
        self.template.body = 'Something else {{1}}'
        self.assertEqual(self.template.variable_ids.mapped('name'), ['1'])

    def test_a_text_that_meta_would_refuse(self):
        for body in ('Hello {{2}}', 'Hello {{1}} {{3}}', 'Hello {{name'):
            with self.assertRaises(UserError):
                self.make_template(body=body)

    def test_fields_that_are_closed(self):
        variable = self.make_template(submit=False).variable_ids[0]
        for path in ('user_ids.password', 'nothing', 'child_ids', 'create_uid.api_key_ids'):
            with self.assertRaises(ValidationError):
                variable.write({'field_type': 'field', 'field_name': path})

    def test_the_actions_menu(self):
        def names():
            self.env.registry.clear_cache()
            bindings = self.env['ir.actions.actions'].with_user(self.seller).get_bindings('res.partner')
            return [action['name'] for action in bindings.get('action', ())]
        before = names()
        self.template.with_user(self.boss).action_allow_multi()
        self.assertEqual(len(names()), len(before) + 1)
        self.template.with_user(self.boss).action_disallow_multi()
        self.assertEqual(names(), before)

    def test_two_with_one_name(self):
        second = self.make_template()
        self.assertEqual((self.template.template_name, second.template_name), ('hello', 'hello_2'))

    def test_only_chosen_people(self):
        self.template.user_ids = self.boss
        Template = self.env['ncollection.whatsapp.template']
        self.assertNotIn(self.template, Template.with_user(self.seller)._nc_can_use_on('res.partner'))
        self.assertIn(self.template, Template.with_user(self.boss)._nc_can_use_on('res.partner'))

    def test_meta_changes_the_state(self):
        self.account._nc_receive_change(self.account, 'message_template_status_update', {
            'event': 'REJECTED', 'message_template_id': self.template.template_uid, 'reason': 'INVALID_FORMAT'})
        self.assertEqual((self.template.status, self.template.error_message), ('rejected', 'INVALID_FORMAT'))
