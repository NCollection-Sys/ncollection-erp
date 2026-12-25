# -*- coding: utf-8 -*-
"""The webhook endpoint over real HTTP. Every other callback test calls the adapter or the engine directly, and the
endpoint itself answered 500 to every request until the first run against A-Cube's sandbox (2026-12-22)."""

import base64
import json
import os
import secrets
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

from odoo.addons.ncollection_uae_einvoicing.tests.common import use_connection

TOKEN = secrets.token_urlsafe(32)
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
             'nc_acube_environment': 'sandbox', 'nc_acube_account': 'own'})
        company.partner_id.nc_tin = '1987654321'
        use_connection(self.provider)
        self.provider.action_nc_webhook_on()
        manager = self.env.ref('ncollection_uae_einvoicing.group_einvoice_manager')
        self.env.user.write({'group_ids': [(4, manager.id)]})
        self.env['ncollection.einvoice.secret'].set_secret(self.provider, 'webhook_token', TOKEN)

    def post(self, body, token=TOKEN, provider=None):
        data = body if isinstance(body, bytes) or hasattr(body, '__next__') else json.dumps(body).encode()
        return self.url_open('/ncollection/einvoice/callback/%d' % (provider or self.provider.id), data=data,
                             headers={'Content-Type': 'application/json', 'X-NC-Webhook-Token': token}).status_code

    def event(self, event_id='e-1'):
        return {'eventId': event_id, 'eventType': 'invoice.outbound', 'status': 'accepted', 'invoiceUuid': DOCUMENT}

    def of_this_company(self):
        """As if this company had sent DOCUMENT; the test server runs in this process."""
        return patch.object(type(self.env['ncollection.einvoice.submission']), 'search_count',
                            lambda *_args, **_kwargs: 1)

    def logged(self):
        return self.env['ncollection.einvoice.webhook'].sudo().search([('provider_id', '=', self.provider.id)])

    def test_a_genuine_event_is_stored_once_and_answered_200(self):
        with self.of_this_company():
            self.assertEqual(self.post(self.event()), 200)
            self.assertEqual(self.post(self.event()), 200)
        self.assertEqual(self.logged().mapped('delivery_count'), [2])

    def test_a_stranger_learns_and_changes_nothing(self):
        self.assertEqual(self.post(self.event(), token='x' * 43), 401)
        self.assertEqual(self.post(self.event(), provider=self.provider.id + 100000), 401)
        self.assertFalse(self.logged())

    def test_a_webhook_that_was_not_switched_on_is_a_stranger(self):
        self.assertFalse(self.provider.copy_data()[0].get('nc_webhook_enabled'))
        self.provider.sudo().action_nc_webhook_off()
        self.assertEqual(self.post(self.event()), 401)
        self.assertFalse(self.logged())

    def test_events_without_an_id_are_all_acted_on(self):
        with self.of_this_company():
            for status in ('delivered', 'accepted'):
                event = {'eventType': 'invoice.outbound', 'status': status, 'invoiceUuid': DOCUMENT}
                self.assertEqual(self.post(event), 200)
        self.assertEqual(len(self.logged()), 2)
        self.assertNotIn(DOCUMENT, str(self.logged().read()))

    def test_the_operators_account_answers_the_same_and_keeps_nothing_of_others(self):
        for account in ('own', 'platform'):
            if account == 'platform':  # another account is another connection, and its switch starts off
                old, self.provider = self.provider, self.env['ncollection.einvoice.provider'].sudo().create({
                    'name': 'A-Cube HTTP 2', 'company_id': self.provider.company_id.id, 'adapter': 'acube',
                    'nc_acube_environment': 'sandbox', 'nc_acube_account': account})
                old.action_nc_drain()
                use_connection(self.provider)
                self.env['ncollection.einvoice.secret'].set_secret(self.provider, 'webhook_token', TOKEN)
                self.assertEqual(self.post(self.event()), 401)
            self.provider.sudo().action_nc_webhook_on()
            self.assertEqual(self.post(self.event()), 200)
            self.assertEqual(self.post(dict(self.event('e-2'), eventType='invoice.inbound')), 200)
        self.assertFalse(self.logged())

    def test_a_malformed_body_is_refused(self):
        self.assertEqual(self.post(b'{nope'), 400)
        self.assertFalse(self.logged())

    def test_a_body_beyond_the_limit_is_refused_with_or_without_a_length(self):
        self.assertEqual(self.post(b'x' * (1024 * 1024 + 1)), 413)
        chunked = (b'x' * 65536 for _ in range(20))
        self.assertIn(self.post(chunked), (400, 413))  # 400: a server that does not take chunked bodies sees none
        self.assertFalse(self.logged())
