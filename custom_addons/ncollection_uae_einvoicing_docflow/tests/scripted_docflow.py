# -*- coding: utf-8 -*-
"""A stand-in for the DocFlow API that implements ONLY what its public reference states (read 2026-12-25). It is not a
recording: it proves that the adapter speaks the documented interface, never that DocFlow behaves that way. Where the
reference shows no answer (the login, the UBL submission) the shape is this file's ASSUMPTION, and the tests also run
the adapter against other shapes."""

import json
import uuid as uuidlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

from lxml import etree

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing.lib.http_client import HttpResponse

from ..lib import docflow

COMPANY = 'abe95c35-ff7c-4f36-8053-27d3d2e29c96'


class ScriptedDocflow:

    def __init__(self, trn, company=COMPANY):
        self.company = {'id': company, 'name': 'Company', 'status': 'Active', 'trn': trn, 'networkRegistration': {
            'participantId': trn[:10], 'countryCode': 'AE', 'status': 'Registered'}}
        self.documents, self.calls, self.posted = {}, [], []
        self.logins = 0
        self.expire_tokens = False
        self.login_envelope = True
        self.company_status = 200
        self.fail_next_post = None  # an HTTP status answered WITHOUT storing anything
        self.after_store = None  # 'lose': time out; 'garble': an unreadable answer; 'no-id': success without an id
        self.listed = True  # False: stored documents are not in the list (yet)
        self.xml_status = 200

    @staticmethod
    def _answer(status, data=None, success=None):
        success = status < 400 if success is None else success
        return HttpResponse(status, json.dumps({
            'success': success, 'message': 'm', 'data': data, 'errors': [] if success else ['refused']}).encode())

    def store(self, xml, status=1, direction='Outgoing'):
        root = etree.fromstring(xml)
        document_id = str(uuidlib.uuid4())
        self.documents[document_id] = {'xml': xml, 'status': status, 'direction': direction,
                                       'number': root.findtext(docflow.CBC + 'ID')}
        return document_id

    def __call__(self, method, url, headers=None, body=None):
        base = docflow.HOSTS['sandbox']
        assert url.startswith(base + '/'), url
        path, _sep, query = url[len(base):].partition('?')
        query = {key: values[0] for key, values in parse_qs(query).items()}
        self.calls.append((method, path))
        if (method, path) == ('POST', '/api/auth/login'):
            if json.loads(body).get('password') != 'right-password':
                return self._answer(401)
            self.logins += 1
            data = {'accessToken': 'token-%d' % self.logins, 'refreshToken': 'r',
                    'expiresUtc': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
            return self._answer(200, data) if self.login_envelope else HttpResponse(200, json.dumps(data).encode())
        if self.expire_tokens or (headers or {}).get('Authorization') != 'Bearer token-%d' % self.logins:
            self.expire_tokens = False
            return self._answer(401)
        parts = path.strip('/').split('/')[2:]
        if parts[0] == 'companies' and method == 'GET':
            if self.company_status != 200:
                return self._answer(self.company_status)
            return self._answer(200, self.company) if parts[1] == self.company['id'] else self._answer(404)
        if parts[0] != 'invoices':
            return self._answer(404)
        if method == 'POST' and parts[1:] == ['ubl']:
            return self._submit(query, body)
        if len(parts) == 1:
            return self._list(query)
        document = self.documents.get(parts[2]) if len(parts) > 2 else None
        if not document:
            return self._answer(404)
        if parts[1] == 'status':
            return self._answer(200, {'id': parts[2], 'status': document['status'], 'approveDate': None,
                                      'paidDate': None})
        if parts[1] == 'xml' and parts[3] == self.company['id']:
            return HttpResponse(self.xml_status, document['xml'] if self.xml_status == 200 else b'')
        return self._answer(404)

    def _submit(self, query, body):
        assert query == {'companyId': self.company['id'], 'submit': 'true'}, query
        if self.fail_next_post:
            status, self.fail_next_post = self.fail_next_post, None
            return self._answer(status)
        self.posted.append(body)
        document_id = self.store(body)
        after, self.after_store = self.after_store, None
        if after == 'lose':
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'ReadTimeout', 'timeout')
        if after == 'garble':
            return HttpResponse(200, b'<html>gateway</html>')
        return self._answer(200, None if after == 'no-id' else {'id': document_id})

    def _list(self, query):
        found = [{'id': key, 'status': docflow.STATUSES[doc['status']], 'direction': doc['direction'],
                  'invoiceNo': doc['number']}
                 for key, doc in self.documents.items() if self.listed and query['search'] in doc['number']]
        page, size = int(query['page']), int(query['pageSize'])
        return self._answer(200, {'items': found[(page - 1) * size:page * size], 'page': page, 'pageSize': size,
                                  'total': len(found)})


def ubl(number, uuid, root='Invoice'):
    return ('<%s xmlns="urn:oasis:names:specification:ubl:schema:xsd:%s-2" xmlns:cbc="%s"><cbc:ID>%s</cbc:ID>'
            '<cbc:UUID>%s</cbc:UUID></%s>' % (root, root, docflow.CBC[1:-1], number, uuid, root)).encode()
