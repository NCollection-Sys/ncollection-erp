# -*- coding: utf-8 -*-
"""Meta's door. Each workspace has its own address (its host decides its database), its own verify token and its own
application secret, so an update can only reach the workspace whose secret signed it."""
import hmac
import json
import logging

from odoo import SUPERUSER_ID, api, fields, http
from odoo.http import request

from ..lib.graph import signature
from ..models.account import WEBHOOK_PATH

_logger = logging.getLogger(__name__)
MAX_BODY = 4 * 1024 * 1024      # Meta's own limit is 3 MB


class WhatsappWebhook(http.Controller):

    @http.route(WEBHOOK_PATH, type='http', auth='public', methods=['GET'], csrf=False, save_session=False,
                sitemap=False, readonly=False)
    def verify(self, **params):
        """Meta asks once, when the address is saved, whether it is ours."""
        token = params.get('hub.verify_token') or ''
        challenge = params.get('hub.challenge') or ''
        if params.get('hub.mode') != 'subscribe' or not token or not challenge.isalnum():
            return request.make_response('', status=403)
        account = next((a for a in self._accounts() if hmac.compare_digest(
            (a.webhook_verify_token or '').encode(), token.encode())), None)
        if not account:
            return request.make_response('', status=403)
        account.webhook_checked = fields.Datetime.now()
        return request.make_response(challenge, headers=[('Content-Type', 'text/plain')])

    @http.route(WEBHOOK_PATH, type='http', auth='public', methods=['POST'], csrf=False, save_session=False,
                sitemap=False)
    def receive(self, **_params):
        size = request.httprequest.content_length
        given = request.httprequest.headers.get('X-Hub-Signature-256') or ''
        if not size or size > MAX_BODY or not given.startswith('sha256='):
            return request.make_response('', status=403)
        body = request.httprequest.get_data()
        accounts = self._accounts()
        signed = accounts.browse([a.id for a in accounts if (secret := a._nc_secret().app_secret)
                                  and hmac.compare_digest(signature(secret, body).encode(), given.encode())])
        if not signed:
            return request.make_response('', status=403)
        try:
            data = json.loads(body)
        except ValueError:
            return request.make_response('', status=400)
        if isinstance(data, dict) and data.get('object') == 'whatsapp_business_account':
            signed._nc_receive(data, signed)
        return request.make_response('')

    def _accounts(self):
        """Live accounts only: a test account is never reached from outside."""
        env = api.Environment(request.env.cr, SUPERUSER_ID, {})
        Account = env['ncollection.whatsapp.account']
        if not Account._nc_licensed():
            return Account
        return Account.search([('mode', '=', 'live')])
