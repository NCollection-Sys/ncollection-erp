# -*- coding: utf-8 -*-
"""The webhook endpoint over real HTTP. Every other callback test calls the adapter or the engine directly, and the
endpoint itself answered 500 to every request until the first run against A-Cube's sandbox (2026-12-22)."""

import base64
import json
import os
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

TOKEN = 'webhook-token-of-this-test-0123456789abcdef'
DOCUMENT = '01a29ba1-539a-7f3d-9d07-579037474185'


@tagged('post_install', '-at_install')
class TestAcubeWebhookHttp(HttpCase):

    def setUp(self):
        super().setUp()
        key = patch.dict(os.environ, {'NC_EINVOICE_SECRET_KEY': base64.b64encode(b'k' * 32).decode()})
        key.start()
        self.addCleanup(key.stop)
        company = self.env['res.company'].create({'name': 'Webhook company'})
        self.env.user.write({'company_ids': [(4, company.id)]})
        self.provider = self.env['ncollection.einvoice.provider'].sudo().create(
            {'name': 'A-Cube HTTP', 'company_id': company.id, 'adapter': 'acube',
             'nc_acube_environment': 'sandbox'})
        manager = self.env.ref('ncollection_uae_einvoicing.group_einvoice_manager')
        self.env.user.write({'group_ids': [(4, manager.id)]})
        self.env['ncollection.einvoice.secret'].set_secret(self.provider, 'webhook_token', TOKEN)

    def post(self, body, token=TOKEN, provider=None):
        data = body if isinstance(body, bytes) or hasattr(body, '__next__') else json.dumps(body).encode()
        return self.url_open('/ncollection/einvoice/callback/%d' % (provider or self.provider.id), data=data,
                             headers={'Content-Type': 'application/json', 'X-NC-Webhook-Token': token}).status_code

    def event(self, event_id='e-1'):
        return {'eventId': event_id, 'eventType': 'invoice.outbound', 'status': 'accepted', 'invoiceUuid': DOCUMENT}

    def logged(self):
        return self.env['ncollection.einvoice.webhook'].sudo().search([('provider_id', '=', self.provider.id)])

    def test_a_genuine_event_is_stored_once_and_answered_200(self):
        self.assertEqual(self.post(self.event()), 200)
        self.assertEqual(self.post(self.event()), 200)
        self.assertEqual(self.logged().mapped('delivery_count'), [2])

    def test_a_stranger_learns_and_changes_nothing(self):
        self.assertEqual(self.post(self.event(), token='x' * 43), 401)
        self.assertEqual(self.post(self.event(), provider=self.provider.id + 100000), 401)
        self.assertFalse(self.logged())

    def test_events_without_an_id_are_all_acted_on(self):
        for status in ('delivered', 'accepted'):
            event = {'eventType': 'invoice.outbound', 'status': status, 'invoiceUuid': DOCUMENT}
            self.assertEqual(self.post(event), 200)
        self.assertEqual(len(self.logged()), 2)
        self.assertNotIn(DOCUMENT, str(self.logged().read()))

    def test_a_malformed_body_is_refused(self):
        self.assertEqual(self.post(b'{nope'), 400)
        self.assertFalse(self.logged())

    def test_a_body_beyond_the_limit_is_refused_with_or_without_a_length(self):
        self.assertEqual(self.post(b'x' * (1024 * 1024 + 1)), 413)
        chunked = (b'x' * 65536 for _ in range(20))
        self.assertIn(self.post(chunked), (400, 413))  # 400: a server that does not take chunked bodies sees none
        self.assertFalse(self.logged())
