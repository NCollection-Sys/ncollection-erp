# -*- coding: utf-8 -*-
import json
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from ..lib.graph import GraphError, TestGraph
from .common import WhatsappCase


@tagged('post_install', '-at_install')
class TestSending(WhatsappCase):

    def test_a_document_message(self):
        message = self.send()
        self.assertEqual((message.number, message.state), (self.number, 'delivered'))
        body = json.loads(message.payload)['template']['components'][0]['parameters']
        self.assertEqual([p['text'] for p in body], ['Sara', 'your order is ready'])
        mail = message.mail_message_id
        self.assertEqual((mail.model, mail.res_id, mail.message_type), ('res.partner', self.customer.id,
                                                                        'whatsapp_message'))
        self.assertEqual(mail.author_id, self.seller.partner_id)
        self.assertIn('Hello Sara, your order is ready', mail.body)
        self.assertEqual((mail.notification_ids.notification_type, mail.notification_ids.notification_status),
                         ('whatsapp', 'sent'))
        self.assertFalse(mail.mail_ids, "never an e-mail as well")

    def test_preview_shows_the_document_and_escapes(self):
        self.customer.name = '<b>Sara</b>'
        composer = self.compose(self.customer)
        self.assertIn('&lt;b&gt;Sara', composer.preview_html)
        self.assertNotIn('<b>Sara', composer.preview_html)

    def test_the_template_is_in_the_customers_language(self):
        self.env['res.lang']._activate_lang('ar_001')
        arabic = self.make_template(name='Marhaba', lang_code='ar', sequence=99)
        Composer = self.env['ncollection.whatsapp.composer'].with_user(self.seller).with_context(
            active_model='res.partner', active_ids=self.customer.ids)
        self.customer.lang = 'ar_001'
        self.assertEqual(Composer.default_get(['template_id'])['template_id'], arabic._nc_can_use_on(
            'res.partner').filtered(lambda t: t.lang_code == 'ar')[0].id)
        self.customer.lang = 'en_US'
        self.assertEqual(self.env['ncollection.whatsapp.template'].browse(
            Composer.default_get(['template_id'])['template_id']).lang_code[:2], 'en')

    def test_an_empty_field_is_never_sent_empty(self):
        row = self.template.variable_ids[:1]
        row.write({'field_type': 'field', 'field_name': 'website'})
        self.customer.website = False
        values = self.template._nc_values(self.customer)
        self.assertEqual(values[row.line_type, row.name], '-')

    def test_what_stops_one(self):
        self.customer.phone = '12'
        composer = self.compose(self.customer)
        self.assertEqual(composer.invalid_count, 1)
        with self.assertRaisesRegex(UserError, 'Invalid number'):
            composer.action_send()
        self.customer.phone = '050 123 4567'
        with self.assertRaisesRegex(UserError, 'Write the text'):
            self.compose(self.customer, free_1=False).action_send()
        self.env['ncollection.whatsapp.blocklist']._nc_set(self.account, self.number, True)
        with self.assertRaisesRegex(UserError, 'asked not'):
            self.compose(self.customer).action_send()
        self.template.status = 'paused'
        with self.assertRaisesRegex(UserError, 'not approved'):
            self.compose(self.customer, phone='+971507654321').action_send()

    def test_many_at_once(self):
        people = self.customer | self.env['res.partner'].create([
            {'name': 'No number'}, {'name': 'Blocked', 'phone': '+971507654321'}])
        self.env['ncollection.whatsapp.blocklist']._nc_set(self.account, '+971507654321', True)
        composer = self.compose(people)
        self.assertEqual((composer.batch, composer.invalid_count, composer.blocked_count), (True, 1, 1))
        messages = self.send(people)
        self.assertEqual({m.partner_id.name: (m.state, m.failure_type) for m in messages}, {
            'Sara': ('delivered', False), 'No number': ('error', 'phone'), 'Blocked': ('cancel', 'blocklist')})
        status = {m.partner_id.name: m.mail_message_id.notification_ids.notification_status for m in messages}
        self.assertEqual(status, {'Sara': 'sent', 'No number': 'exception', 'Blocked': 'canceled'})

    def failing(self, error):
        return patch.object(TestGraph, 'send', side_effect=error)

    def test_a_refusal_is_told_and_can_be_sent_again(self):
        with self.failing(GraphError('Template paused', 132015, 'template')):
            message = self.send()
        self.assertEqual((message.state, message.failure_type), ('error', 'template'))
        self.assertEqual(message.mail_message_id.notification_ids.failure_type, 'nc_wa_template')
        with self.assertRaises(UserError):
            message.with_user(self.seller).action_retry()
        message.with_user(self.boss).action_retry()
        self.assertEqual(message.state, 'outgoing')
        message._nc_send()
        self.assertEqual((message.state, message.failure_type), ('delivered', False))

    def test_only_a_sure_and_passing_failure_is_repeated(self):
        with self.failing(GraphError('Slow down', 130429, 'rate')):
            message = self.send()
        self.assertEqual((message.state, message.tries, message.attempt_at), ('outgoing', 1, False))
        self.assertGreater(message.retry_after, fields.Datetime.now())
        with self.failing(GraphError('no answer', kind='network', unsure=True)):
            message = self.send()
        self.assertEqual((message.state, message.failure_type), ('error', 'network'))

    def test_cut_off_in_the_middle_is_never_repeated(self):
        self.compose(self.customer).action_send()
        message = self.Message.search([], limit=1)
        message.attempt_at = fields.Datetime.now() - timedelta(hours=1)
        with patch.object(TestGraph, 'send') as send:
            message._nc_send()
            send.assert_not_called()
        self.Message._nc_close_cut_off()
        self.assertEqual((message.state, message.failure_type), ('error', 'network'))

    def test_updates_in_any_order(self):
        message = self.send()
        self.status(message.msg_uid, 'read')
        self.status(message.msg_uid, 'sent')
        self.assertEqual(message.state, 'read')
        late = self.send()
        late.state = 'sent'
        self.status(late.msg_uid, 'failed', errors=[{'code': 131026, 'title': 'Message undeliverable'}])
        self.assertEqual((late.state, late.failure_type), ('error', 'phone'))
        self.status(late.msg_uid, 'delivered')
        self.assertEqual(late.state, 'delivered')

    def test_server_action(self):
        action = self.env['ir.actions.server'].create({
            'name': 'Greet', 'model_id': self.env['ir.model']._get_id('res.partner'), 'state': 'nc_whatsapp',
            'nc_wa_template_id': self.template.id})
        nobody = self.env['res.partner'].create({'name': 'No number'})
        action.with_context(active_model='res.partner', active_ids=(self.customer | nobody).ids).run()
        self.assertEqual(self.Message.search([('template_id', '=', self.template.id)]).partner_id, self.customer)

    def test_an_automation_never_stops_the_work(self):
        self.account.active = False
        with self.assertLogs('odoo.addons.ncollection_whatsapp.wizard.composer', 'WARNING'):
            self.env['ncollection.whatsapp.composer']._nc_send_quietly(self.template, self.customer)
