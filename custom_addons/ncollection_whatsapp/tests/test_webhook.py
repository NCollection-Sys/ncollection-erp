# -*- coding: utf-8 -*-
import json

from odoo.tests import HttpCase, tagged

from ..lib.graph import signature
from ..models.account import WEBHOOK_PATH


@tagged('post_install', '-at_install')
class TestWebhook(HttpCase):

    def setUp(self):
        super().setUp()
        self.env['ncollection.workspace.config'].search([]).unlink()
        self.env.registry.clear_cache()
        self.account = self.env['ncollection.whatsapp.account'].create({
            'name': 'Live', 'mode': 'live', 'app_uid': '1', 'phone_uid': '22', 'account_uid': '33',
            'access_token': 'TOKEN-X', 'app_secret': 'SECRET-X',
            'notify_user_ids': [(6, 0, self.env.ref('base.user_admin').ids)]})
        self.env.flush_all()

    def verify(self, **params):
        return self.url_open(WEBHOOK_PATH + '?' + '&'.join(f'hub.{k}={v}' for k, v in params.items()))

    def test_verification(self):
        token = self.account.webhook_verify_token
        good = self.verify(mode='subscribe', verify_token=token, challenge='12345')
        self.assertEqual((good.status_code, good.text), (200, '12345'))
        self.account.invalidate_recordset()
        self.assertTrue(self.account.webhook_checked)
        self.assertEqual(self.verify(mode='subscribe', verify_token='x', challenge='1').status_code, 403)
        self.assertEqual(self.verify(mode='subscribe', verify_token=token, challenge='<b>').status_code, 403)

    def call(self, body, secret='SECRET-X', sign=None):
        body = json.dumps(body).encode()
        return self.url_open(WEBHOOK_PATH, data=body, headers={
            'Content-Type': 'application/json', 'X-Hub-Signature-256': sign or signature(secret, body)}).status_code

    def update(self, account='33', phone='22', uid='w1'):
        return {'object': 'whatsapp_business_account', 'entry': [{'id': account, 'changes': [{
            'field': 'messages', 'value': {
                'metadata': {'phone_number_id': phone},
                'contacts': [{'wa_id': '971501234567', 'profile': {'name': 'S'}}],
                'messages': [{'from': '971501234567', 'id': uid, 'type': 'text', 'text': {'body': 'Hi'}}]}}]}]}

    def count(self):
        return self.env['ncollection.whatsapp.message'].search_count([('message_type', '=', 'inbound'),
                                                                      ('account_id', '=', self.account.id)])

    def test_only_what_meta_signed(self):
        self.assertEqual(self.call(self.update(), secret='other'), 403)
        self.assertEqual(self.call(self.update(), sign='sha256='), 403)
        self.assertEqual(self.call(self.update(), sign=signature('', json.dumps(self.update()).encode())), 403)
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.call(self.update()), 200)
        self.assertEqual(self.call(self.update()), 200)
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.call(self.update(phone='99', uid='w2')), 200)
        self.assertEqual(self.call(self.update(account='99', uid='w3')), 200)
        self.assertEqual(self.count(), 1, "another number's messages are not ours")

    def test_a_test_account_is_closed_to_the_outside(self):
        self.account.mode = 'test'
        self.env.flush_all()
        self.assertEqual(self.call(self.update()), 403)
