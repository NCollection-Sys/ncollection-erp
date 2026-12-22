# -*- coding: utf-8 -*-
"""A stand-in for the A-Cube Gov AE API that implements ONLY what its published OpenAPI document states
(fetched 2026-12-19): paths, filters, pages, field names, statuses. It is not a recording of the real provider: what it
proves is that the adapter speaks the published contract, never that A-Cube behaves that way."""

import base64
import json
import time
import uuid as uuidlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

from lxml import etree

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract

from ..lib import acube

CBC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2'
CAC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2'
HIDDEN = ('xml', 'tdd', 'collection', 'visible')


def jwt(exp):
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip('=')
    return '%s.%s.sig' % (part({'alg': 'none'}), part({'exp': exp}))


class ScriptedAcube:

    def __init__(self, tin, legal_entities=None):
        self.linked = {tin}  # the legal entities this login reaches
        self.legal_entities = legal_entities  # None: a sub-account, which may not list them (403)
        self.documents = {}
        self.calls = []
        self.posted = []
        self.logins = 0
        self.expire_tokens = False
        self.fail_next_post = None  # an HTTP status answered WITHOUT storing anything
        self.lose_next_answer = False  # store the document, then time out
        self.garble_next_answer = False  # store the document, then answer 201 with an unreadable body
        self.crash_after_store = False  # store the document, answer 502
        self.list_status = self.source_status = 200
        self.index_delay = False  # a stored document is not listed until it is made visible
        self.predefined = {'9900000097', '9900000098', '9900000099'}
        self.clock = datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc)
        self.headers = {}
        self.entity_status = 'Active'
        self.page_cap = 100  # the server's own largest page
        self.on_list = None  # called after each list answer: documents arriving while pages are read

    # ------------------------------------------------------------------ the network side (test helpers)
    def store(self, collection, number, xml, owner, other, direction='outgoing', status='processed', type_code=None,
              created=None):
        uuid = str(uuidlib.uuid4())
        self.clock += timedelta(seconds=1)
        ours, theirs = ({'name': 'n', 'identifier': '0235:' + tin, 'country': 'AE'} for tin in (owner, other))
        sender, recipient = (ours, theirs) if direction == 'outgoing' else (theirs, ours)
        self.documents[uuid] = {
            'uuid': uuid, 'ownerFiscalId': owner, 'legalEntityUuid': str(uuidlib.uuid5(uuidlib.NAMESPACE_DNS, owner)),
            'documentType': collection[:-1], 'documentTypeCode': int(type_code or (
                380 if collection == 'invoices' else 381)),
            'direction': direction, 'status': status, 'sender': sender, 'recipient': recipient,
            'invoiceNumber' if collection == 'invoices' else 'creditNoteNumber': number,
            'externalReferenceId': None, 'createdAt': (created or self.clock).isoformat(), 'updatedAt': None,
            'reportingStatus': 'pending',
            'collection': collection, 'xml': xml, 'tdd': None, 'visible': not self.index_delay}
        return uuid

    @staticmethod
    def entity_uuid(tin):
        return str(uuidlib.uuid5(uuidlib.NAMESPACE_DNS, tin))

    def _entity(self, tin):
        return {'uuid': self.entity_uuid(tin), 'tin': tin, 'status': self.entity_status, 'nameEn': 'Company ' + tin,
                'vatTrn': tin + '00003', 'isEnabled': True, 'smpSyncAt': '2026-12-20T00:00:00+00:00',
                'enabledCapabilities': [{'key': 'billing.invoice'}, {'key': 'billing.credit_note'}]}

    def receive(self, number, xml, owner, sender, collection='invoices', **extra):
        return self.store(collection, number, xml, owner, sender, direction='incoming', status='received', **extra)

    # ------------------------------------------------------------------ the API
    def _answer(self, status, data=None):
        return acube.HttpResponse(status, json.dumps(data if data is not None else {}).encode(), dict(self.headers))

    def __call__(self, method, url, headers=None, body=None, timeout=None):
        self.calls.append((method, url))
        if url == acube.LOGIN_URL:
            if json.loads(body).get('password') != 'right-password':
                return self._answer(401)
            self.logins += 1
            return self._answer(200, {'token': jwt(time.time() + 86400)})
        assert url.startswith(acube.HOSTS['sandbox']), url
        if not (headers or {}).get('Authorization', '').startswith('Bearer ') or self.expire_tokens:
            self.expire_tokens = False
            return self._answer(401)
        path, _sep, query = url[len(acube.HOSTS['sandbox']):].partition('?')
        query = {key: values[0] for key, values in parse_qs(query).items()}
        parts = path.strip('/').split('/')
        if parts == ['legal-entities'] and method == 'GET':
            if self.legal_entities is None:
                return self._answer(403)
            return self._answer(200, [self._entity(tin) for tin in self.legal_entities])
        if parts[0] == 'legal-entities' and len(parts) == 2 and method == 'GET':
            tin = next((tin for tin in self.legal_entities or () if self.entity_uuid(tin) == parts[1]), None)
            return self._answer(200, self._entity(tin)) if tin else self._answer(404)
        if parts[0] not in ('invoices', 'credit-notes'):
            return self._answer(404)
        if method == 'POST':
            return self._post(parts, body)
        if len(parts) == 1:
            return self._list(parts[0], query)
        doc = self.documents.get(parts[1])
        if not doc or doc['collection'] != parts[0] or doc['ownerFiscalId'] not in self.linked:
            return self._answer(404)
        if len(parts) == 2:
            return self._answer(200, self._public(doc))
        if parts[2:] == ['tdd']:
            return acube.HttpResponse(200, doc['tdd']) if doc['tdd'] else acube.HttpResponse(204, b'')
        if parts[2:] == ['source']:
            return acube.HttpResponse(self.source_status, doc['xml'] if self.source_status == 200 else b'')
        return self._answer(404)

    @staticmethod
    def _public(doc):
        return {key: value for key, value in doc.items() if key not in HIDDEN}

    def _post(self, parts, body):
        if len(parts) != 1:
            return self._answer(405)  # the retired /invoices/outgoing
        if self.fail_next_post:
            status, self.fail_next_post = self.fail_next_post, None
            return self._answer(status, {'violations': [{'propertyPath': 'x', 'message': 'm', 'code': 'ibr-001-ae'}]}
                                if status in (400, 422) else {})
        self.posted.append(parts[0])
        root = etree.fromstring(body)
        tins = {role: root.findtext('{%s}Accounting%sParty/{%s}Party/{%s}EndpointID' % (CAC, role, CAC, CBC))
                for role in ('Supplier', 'Customer')}
        code = root.findtext('{%s}InvoiceTypeCode' % CBC) or root.findtext('{%s}CreditNoteTypeCode' % CBC) or '381'
        owner, other = tins['Supplier'], tins['Customer']
        if code in ('389', '261'):
            owner, other = other, owner
        if owner not in self.linked:
            return self._answer(404, {'detail': 'legal entity not found'})
        uuid = self.store(parts[0], root.findtext('{%s}ID' % CBC), body, owner, other, type_code=code,
                          status='accepted' if other in self.predefined else 'processed')
        if self.lose_next_answer:
            self.lose_next_answer = False
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'ReadTimeout', 'timeout')
        if self.garble_next_answer:
            self.garble_next_answer = False
            return acube.HttpResponse(201, b'<html>gateway</html>')
        if self.crash_after_store:
            self.crash_after_store = False
            return self._answer(502)
        return self._answer(201, self._public(self.documents[uuid]))

    def _list(self, collection, query):
        if self.list_status != 200:
            return self._answer(self.list_status)
        number_key = 'invoiceNumber' if collection == 'invoices' else 'creditNoteNumber'
        since = query.get('createdAt[gte]')
        items = [
            doc for doc in self.documents.values()
            if doc['collection'] == collection and doc['visible'] and doc['ownerFiscalId'] in self.linked
            and query.get('direction', doc['direction']) == doc['direction']
            and query.get('tin', doc['ownerFiscalId']) == doc['ownerFiscalId']
            and query.get(number_key, '') in doc[number_key]  # "also with a part of it"
            and (not since or datetime.fromisoformat(doc['createdAt']) >= datetime.fromisoformat(since))]
        items.sort(key=lambda doc: doc['createdAt'], reverse=True)
        size = min(int(query.get('itemsPerPage', 30)), self.page_cap)
        page = int(query.get('page', 1))
        answer = self._answer(200, [self._public(doc) for doc in items[(page - 1) * size:page * size]])
        if self.on_list:
            self.on_list(collection, page)
        return answer


def ubl(number, seller, buyer, type_code='380', uuid='f12f329f-6430-4399-b661-7c5cd9c3a9e6'):
    """The few elements the adapter and the scripted server read; not a valid PINT-AE document."""
    credit = type_code in ('381', '81', '261')
    root = 'CreditNote' if credit else 'Invoice'
    parties = ''.join(
        '<cac:Accounting%sParty><cac:Party><cbc:EndpointID schemeID="0235">%s</cbc:EndpointID></cac:Party>'
        '</cac:Accounting%sParty>' % (role, tin, role) for role, tin in (('Supplier', seller), ('Customer', buyer)))
    return (
        '<%(root)s xmlns="urn:oasis:names:specification:ubl:schema:xsd:%(root)s-2" xmlns:cbc="%(cbc)s" '
        'xmlns:cac="%(cac)s"><cbc:ID>%(number)s</cbc:ID><cbc:UUID>%(uuid)s</cbc:UUID>'
        '<cbc:%(root)sTypeCode>%(code)s</cbc:%(root)sTypeCode>%(parties)s</%(root)s>'
        % {'root': root, 'cbc': CBC, 'cac': CAC, 'number': number, 'uuid': uuid, 'code': type_code,
           'parties': parties}).encode()
