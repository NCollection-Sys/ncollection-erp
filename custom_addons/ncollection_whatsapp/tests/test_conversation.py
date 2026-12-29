# -*- coding: utf-8 -*-
import base64
from datetime import timedelta

from markupsafe import Markup

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import WhatsappCase

PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==')


@tagged('post_install', '-at_install')
class TestConversation(WhatsappCase):

    def answer(self, channel, user=None, **values):
        last = self.Message.search([], limit=1).id or 0
        channel.with_user(user or self.boss).message_post(**{
            'body': 'Yes', 'message_type': 'comment', 'subtype_xmlid': 'mail.mt_comment', **values})
        return self.Message.search([('id', '>', last)], order='id')

    def test_a_new_customer(self):
        channel = self.receive('Hi *there* <script>', number='+201001234567')
        self.assertEqual(channel.channel_member_ids.partner_id, self.boss.partner_id, "the default user, nobody else")
        partner = channel.nc_wa_partner_id
        self.assertEqual((partner.name, partner.nc_whatsapp, partner.country_id.code),
                         ('Sara W', '+201001234567', 'EG'))
        mail = channel.message_ids.filtered(lambda m: m.message_type == 'whatsapp_message')
        self.assertEqual(mail.author_id, partner)
        self.assertIn('<strong>there</strong>', mail.body)
        self.assertNotIn('<script', mail.body)
        self.assertTrue(channel._nc_wa_open())

    def test_the_answer_goes_to_who_wrote(self):
        sent = self.send()
        channel = self.receive('Thanks', context={'id': sent.msg_uid})
        self.assertEqual(channel.channel_member_ids.partner_id, self.seller.partner_id)
        self.assertEqual(channel.nc_wa_partner_id, self.customer, "found by the phone, not made again")
        self.assertEqual(sent.state, 'replied')
        self.assertIn('Thanks', self.customer.message_ids[0].body, "the answer is on the document too")

    def test_after_the_response_time(self):
        sent = self.send()
        self.env.cr.execute("UPDATE ncollection_whatsapp_message SET create_date = %s WHERE id = %s",
                            [fields.Datetime.now() - timedelta(days=16), sent.id])
        self.assertEqual(self.receive('Late').channel_member_ids.partner_id, self.boss.partner_id)

    def test_the_same_update_twice(self):
        channel = self.receive('One')
        self.receive('One')
        self.assertEqual(self.Message.search_count([('msg_uid', '=', 'in1')]), 1)
        self.receive('Two', uid='in2')
        self.assertEqual(len(channel.message_ids.filtered(lambda m: m.message_type == 'whatsapp_message')), 2)

    def test_answering(self):
        channel = self.receive()
        message = self.answer(channel, body=Markup('Yes <b>of course</b>'))
        self.assertEqual((message.number, message.state), (self.number, 'outgoing'))
        self.assertIn('Yes *of course*', message.payload)
        message._nc_send()
        self.assertEqual(message.mail_message_id._nc_wa_status().state, 'delivered')
        note = self.answer(channel, subtype_xmlid='mail.mt_note')
        self.assertFalse(note, "a note stays inside")

    def test_files_go_one_by_one(self):
        channel = self.receive()
        files = self.env['ir.attachment'].with_user(self.boss).create([
            {'name': 'a.png', 'raw': PNG, 'res_model': 'mail.compose.message', 'res_id': 0},
            {'name': 'b.pdf', 'raw': b'%PDF-1.4 x', 'res_model': 'mail.compose.message', 'res_id': 0}])
        first, second = self.answer(channel, body='See', attachment_ids=files.ids)
        self.assertIn('"caption": "See"', first.payload)
        self.assertIn('"filename": "b.pdf"', second.payload)
        self.assertNotIn('caption', second.payload)
        bad = self.env['ir.attachment'].with_user(self.boss).create({
            'name': 'x.zip', 'raw': b'PK\x03\x04', 'res_model': 'mail.compose.message', 'res_id': 0})
        with self.assertRaisesRegex(UserError, 'does not take the file'):
            self.answer(channel, attachment_ids=bad.ids)

    def test_after_24_hours_only_a_template(self):
        channel = self.receive()
        channel.nc_wa_last_received = fields.Datetime.now() - timedelta(hours=25)
        with self.assertRaisesRegex(UserError, '24 hours'):
            self.answer(channel)
        template = self.make_template(model_id=self.env['ir.model']._get_id('discuss.channel'), body='Hello {{1}}')
        self.env['ncollection.whatsapp.composer'].with_user(self.boss).with_context(
            active_model='discuss.channel', active_ids=channel.ids).create({'template_id': template.id}).action_send()
        message = self.Message.search([], limit=1)
        self.assertEqual((message.number, message.template_id), (self.number, template))
        self.assertIn('Hello Sara', channel.message_ids[0].body)

    def test_choices(self):
        channel = self.receive()
        item = self.env['ncollection.whatsapp.interactive'].create({
            'name': 'Help', 'interactive_type': 'button', 'body': 'How?',
            'button_ids': [(0, 0, {'name': 'Sales'}), (0, 0, {'name': 'Support'})]})
        self.env['ncollection.whatsapp.interactive.composer'].with_user(self.boss).create({
            'channel_id': channel.id, 'interactive_id': item.id}).action_send()
        self.assertIn('"interactive"', self.Message.search([], limit=1).payload)
        self.receive(uid='in3', type='interactive', interactive={'button_reply': {'id': '1', 'title': 'Sales'}})
        self.assertIn('Sales', channel.message_ids[0].body)

    def test_stop_and_start(self):
        channel = self.receive('STOP')
        self.assertTrue(self.env['ncollection.whatsapp.blocklist']._nc_blocked(self.account, [self.number]))
        with self.assertRaisesRegex(UserError, 'asked not'):
            self.answer(channel)
        self.receive('ابدأ', uid='in2')
        self.assertFalse(self.env['ncollection.whatsapp.blocklist']._nc_blocked(self.account, [self.number]))

    def test_nobody_else_reads_or_writes(self):
        channel = self.receive()
        with self.assertRaises(AccessError):
            channel.with_user(self.other).read(['name'])
        with self.assertRaises(AccessError):
            self.answer(channel, user=self.other)
        portal = self.env['res.users'].create({
            'name': 'P', 'login': 'wa_portal', 'group_ids': [(6, 0, self.env.ref('base.group_portal').ids)]})
        with self.assertRaises(AccessError):
            self.answer(channel, user=portal)

    def test_a_number_that_changed(self):
        channel = self.receive()
        self.receive(uid='in2', type='system', system={'wa_id': '971507654321'})
        self.assertEqual(channel.nc_wa_number, '+971507654321')

    def test_one_unreadable_update_does_not_lose_the_next(self):
        self.account._nc_receive_change(self.account, 'messages', {'messages': [
            {'from': '971501234567', 'id': 'bad', 'type': 'image', 'image': {'id': 'x'}},
            {'from': [], 'id': 'worse', 'type': 'text'},
            {'from': '971501234567', 'id': 'good', 'type': 'text', 'text': {'body': 'still here'}}]})
        self.assertTrue(self.Message.search([('msg_uid', '=', 'good')]))
        self.assertIn('could not be fetched', self.Message.search([('msg_uid', '=', 'bad')]).body)

    def test_reading_marks_the_customers_message(self):
        channel = self.receive()
        inbound = self.Message.search([('msg_uid', '=', 'in1')])
        member = channel.channel_member_ids[0].with_user(self.boss)
        member._mark_as_read(inbound.mail_message_id.id)
        self.assertEqual((inbound.state, inbound.read_pending), ('read', True))
