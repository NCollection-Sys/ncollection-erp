# -*- coding: utf-8 -*-
"""Meta's WhatsApp Cloud API: the one place that talks to it, and its stand-in for test accounts.

The host is fixed. Tokens travel in headers only and never reach a log line or an error text."""
import hashlib
import hmac
import logging
import re
import uuid

import requests

_logger = logging.getLogger(__name__)

HOST = 'https://graph.facebook.com'
DEFAULT_VERSION = 'v24.0'
VERSION = re.compile(r'^v[0-9]{1,2}\.[0-9]$')
TIMEOUT = (5, 20)
UPLOAD_TIMEOUT = (5, 60)
MAX_DOWNLOAD = 100 * 1024 * 1024
# where Meta serves the files customers send
MEDIA_HOSTS = ('.fbsbx.com', '.facebook.com', '.fbcdn.net', '.whatsapp.net')

_RATE = {4, 80007, 130429, 131048, 131056}
_TEMPORARY = {1, 2, 131000, 131016, 133004}
_ACCOUNT = {0, 3, 10, 190, 368, 131005, 131031, 131042, 131045, 133005, 133006, 133010}
_TEMPLATE = {132000, 132001, 132005, 132007, 132012, 132015, 132016, 132068, 132069}
_PHONE = {131026, 131030, 131021}
_BLOCKED = {130403, 131050}


class GraphError(Exception):
    """``kind``: account, template, phone, blocked, window, rate, temporary, network, unknown.
    ``unsure``: the request may have reached Meta, so it must never be repeated by itself."""

    def __init__(self, message, code=0, kind='unknown', unsure=False):
        super().__init__(message)
        self.code, self.kind, self.unsure = code, kind, unsure


def kind_of(code):
    for codes, kind in ((_RATE, 'rate'), (_TEMPORARY, 'temporary'), (_ACCOUNT, 'account'), (_TEMPLATE, 'template'),
                        (_PHONE, 'phone'), (_BLOCKED, 'blocked')):
        if code in codes:
            return kind
    if 200 <= code <= 299:
        return 'account'
    return 'window' if code == 131047 else 'unknown'


def signature(secret, body):
    return 'sha256=' + hmac.new((secret or '').encode(), body, hashlib.sha256).hexdigest()


class Graph:
    test = False

    def __init__(self, token, phone_id='', waba_id='', app_id='', app_secret='', version=DEFAULT_VERSION):
        self.token, self.phone_id, self.waba_id = token or '', phone_id or '', waba_id or ''
        self.app_id, self.app_secret = app_id or '', app_secret or ''
        self.version = version if VERSION.fullmatch(version or '') else DEFAULT_VERSION

    # ------------------------------------------------------------ transport
    def _call(self, method, path, timeout=TIMEOUT, headers=None, **kwargs):
        url = f'{HOST}/{self.version}/{path.lstrip("/")}'
        headers = {'Authorization': f'Bearer {self.token}', **(headers or {})}
        params = dict(kwargs.pop('params', None) or {})
        if self.app_secret and self.token:      # accepted always, required when the app asks for it
            params['appsecret_proof'] = hmac.new(
                self.app_secret.encode(), self.token.encode(), hashlib.sha256).hexdigest()
        try:
            response = requests.request(method, url, headers=headers, params=params, timeout=timeout,
                                        allow_redirects=False, **kwargs)
        except requests.exceptions.ConnectTimeout as error:
            raise GraphError("Meta could not be reached.", kind='temporary') from error
        except requests.exceptions.Timeout as error:
            raise GraphError("Meta did not answer in time.", kind='network', unsure=True) from error
        except requests.exceptions.RequestException as error:
            raise GraphError("The connection to Meta failed.", kind='network', unsure=method != 'GET') from error
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code >= 400 or (isinstance(data, dict) and data.get('error')):
            raise self._error(data, response.status_code)
        return data

    def _error(self, data, status):
        error = data.get('error') if isinstance(data, dict) else None
        error = error if isinstance(error, dict) else {}
        try:
            code = int(error.get('code') or 0)
        except (TypeError, ValueError):
            code = 0
        details = error.get('error_data')
        details = details.get('details') if isinstance(details, dict) else None
        text = (error.get('error_user_msg') or details or error.get('message') or f'HTTP {status}')
        for secret in filter(None, (self.token, self.app_secret)):     # "Malformed access token EAAB..."
            text = str(text).replace(secret, "***")
        if not error:
            return GraphError(str(text)[:500], kind='network', unsure=status >= 500)
        return GraphError(str(text)[:500], code, kind_of(code))

    # ------------------------------------------------------------ messages
    def send(self, to, payload, recipient=None):
        body = {'messaging_product': 'whatsapp', 'recipient_type': 'individual', **payload}
        if to:
            body['to'] = to
        else:
            body['recipient'] = recipient
        data = self._call('POST', f'{self.phone_id}/messages', json=body)
        messages = data.get('messages') or [{}]
        if not messages[0].get('id'):
            raise GraphError("Meta gave no message number.", unsure=True)
        return messages[0]['id'], (data.get('contacts') or [{}])[0]

    def mark_read(self, message_id):
        self._call('POST', f'{self.phone_id}/messages', json={
            'messaging_product': 'whatsapp', 'status': 'read', 'message_id': message_id})

    # ------------------------------------------------------------ files
    def upload(self, name, mimetype, content):
        data = self._call('POST', f'{self.phone_id}/media', timeout=UPLOAD_TIMEOUT,
                          data={'messaging_product': 'whatsapp', 'type': mimetype},
                          files={'file': (name, content, mimetype)})
        if not data.get('id'):
            raise GraphError("Meta did not accept the file.")
        return data['id']

    def download(self, media_id):
        info = self._call('GET', str(media_id), params={'phone_number_id': self.phone_id})
        url = info.get('url') or ''
        host = requests.utils.urlparse(url).hostname or ''
        if not url.startswith('https://') or not host.endswith(MEDIA_HOSTS):
            raise GraphError("Meta gave no usable address for the file.")
        try:
            with requests.get(url, headers={'Authorization': f'Bearer {self.token}'}, timeout=UPLOAD_TIMEOUT,
                              stream=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    raise GraphError("The file could not be fetched.")
                content = b''
                for chunk in response.iter_content(256 * 1024):
                    content += chunk
                    if len(content) > MAX_DOWNLOAD:
                        raise GraphError("The file is too large.")
        except requests.exceptions.RequestException as error:
            raise GraphError("The file could not be fetched.", kind='network') from error
        return content, (info.get('mime_type') or 'application/octet-stream').split(';')[0].strip()

    def upload_sample(self, name, mimetype, content):
        """The sample file of a template header: Meta's resumable upload, which answers with a handle."""
        session = self._call('POST', f'{self.app_id}/uploads', params={
            'file_name': name, 'file_length': len(content), 'file_type': mimetype})
        data = self._call('POST', session.get('id') or '', timeout=UPLOAD_TIMEOUT, data=content,
                          headers={'Authorization': f'OAuth {self.token}', 'file_offset': '0'})
        if not data.get('h'):
            raise GraphError("Meta did not accept the sample file.")
        return data['h']

    # ------------------------------------------------------------ account
    def phone(self):
        return self._call('GET', self.phone_id, params={
            'fields': 'display_phone_number,verified_name,quality_rating'})

    def account(self):
        return self._call('GET', self.waba_id, params={'fields': 'id,name'})

    def subscribed(self):
        return bool(self._call('GET', f'{self.waba_id}/subscribed_apps').get('data'))

    def subscribe(self, callback_url=None, verify_token=None):
        extra = {'override_callback_uri': callback_url, 'verify_token': verify_token} if callback_url else {}
        self._call('POST', f'{self.waba_id}/subscribed_apps', json=extra)

    def register(self, pin):
        self._call('POST', f'{self.phone_id}/register', json={'messaging_product': 'whatsapp', 'pin': pin})

    # ------------------------------------------------------------ templates
    def templates(self):
        path, params = f'{self.waba_id}/message_templates', {
            'fields': 'id,name,language,status,category,components,parameter_format,quality_score,rejected_reason',
            'limit': 100}
        for _page in range(50):
            data = self._call('GET', path, params=params)
            yield from data.get('data') or []
            after = ((data.get('paging') or {}).get('cursors') or {}).get('after')
            if not after or not (data.get('paging') or {}).get('next'):
                return
            params = {**params, 'after': after}

    def template(self, template_id):
        return self._call('GET', template_id, params={
            'fields': 'id,name,language,status,category,components,parameter_format,quality_score,rejected_reason'})

    def create_template(self, values):
        return self._call('POST', f'{self.waba_id}/message_templates', json=values)

    def edit_template(self, template_id, values):
        return self._call('POST', template_id, json=values)

    def delete_template(self, template_id, name):
        self._call('DELETE', f'{self.waba_id}/message_templates', params={'hsm_id': template_id, 'name': name})


class TestGraph(Graph):
    """A test account: every call succeeds here and nothing leaves the server."""
    test = True
    __test__ = False        # not a test case, whatever its name says

    def _call(self, method, path, timeout=None, headers=None, **kwargs):
        return {}

    def send(self, to, payload, recipient=None):
        return f'wamid.test.{uuid.uuid4().hex}', {'wa_id': (to or '').lstrip('+')}

    def upload(self, name, mimetype, content):
        return f'test-{uuid.uuid4().hex}'

    upload_sample = upload

    def download(self, media_id):
        raise GraphError("A test account receives no files.")

    def phone(self):
        return {'display_phone_number': '', 'verified_name': '', 'quality_rating': 'UNKNOWN'}

    def subscribed(self):
        return True

    def templates(self):
        return iter(())

    def create_template(self, values):
        return {'id': f'test{uuid.uuid4().int % 10 ** 15}', 'status': 'APPROVED', 'category': values.get('category')}

    def edit_template(self, template_id, values):
        return {'success': True, 'status': 'APPROVED'}
