# -*- coding: utf-8 -*-
"""The DocFlow adapter against a SCRIPTED server shaped by DocFlow's public reference (scripted_docflow.py). NOT
recorded answers: no DocFlow account exists. The engine's contract suite runs unchanged for submission, lookup, status
and classification; its callback tests are re-stated, because a DocFlow event is only a signed reason to look."""

import base64
import hashlib
import hmac
import json
import os
import secrets as pysecrets
import time
import types
import uuid as uuidlib
from unittest.mock import patch

from odoo.tests import BaseCase, tagged

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing.lib.http_client import HttpResponse
from odoo.addons.ncollection_uae_einvoicing.tests.adapter_contract import AdapterContractMixin

from ..lib import docflow
from .scripted_docflow import COMPANY, ScriptedDocflow, ubl

KEY = pysecrets.token_bytes(32)
TIN, TRN = '1987654321', '198765432100003'
OTHER = '7c9e6679-7425-40de-944b-e07fc1f90ae7'


def provider_of(tin=TIN, trn=TRN, company=COMPANY, environment='sandbox', provider_id=77, database='tenanta'):
    return types.SimpleNamespace(
        id=provider_id, nc_docflow_environment=environment, nc_docflow_company=company, database=database,
        company_id=types.SimpleNamespace(id=1, partner_id=types.SimpleNamespace(nc_tin=tin, nc_trn=trn)))


def event(kind='invoice.sent', **changes):
    about = {'invoiceId': str(uuidlib.uuid4()), 'invoiceNo': 'INV-1', 'direction': 'Outgoing',
             'previousStatus': 'Issued', 'status': 'Sent', 'error': None}
    about.update(changes.pop('data', {}))
    return json.dumps(dict({'eventId': 'evt-1', 'type': kind, 'schemaVersion': 1, 'companyId': COMPANY,
                            'occurredAt': '2026-12-25T10:00:00Z', 'data': about}, **changes)).encode()


def signed(body, key=KEY, at=None, event_id='evt-1', extra=''):
    stamp = str(int(at if at is not None else time.time()))
    digest = hmac.new(key, stamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
    return {'X-DocFlow-Event-Id': event_id, 'X-DocFlow-Signature': 't=%s%s,v1=%s' % (stamp, extra, digest)}


class DocflowCase(BaseCase):

    def make_adapter(self, provider=None):
        docflow._TOKENS.clear()
        self.addCleanup(docflow._TOKENS.clear)
        self.server = ScriptedDocflow(TRN)
        self.values = {'email': 'ops@example.com', 'password': 'right-password',
                       'webhook_secret': base64.b64encode(KEY).decode()}

        def read(name):
            if name not in self.values:
                raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'secret-not-set', name)
            return self.values[name]
        return docflow.DocflowAdapter(provider or provider_of(), read, transport=self.server)

    def make_request(self, key_suffix='', number=None):
        uuid = str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, 'doc' + key_suffix))
        xml = ubl(number or 'INV/2026/0001' + key_suffix, uuid)
        digest = hashlib.sha256(xml).hexdigest()
        return contract.SubmissionRequest(
            einvoice_uuid=uuid, revision=1, document_kind='invoice', type_code='380', xml=xml, xml_sha256=digest,
            idempotency_key=contract.idempotency_key(uuid, 1, digest), correlation_id='corr-1',
            seller_endpoint='0235:' + TIN, buyer_endpoint='0235:1345678901',
            customization_id='urn:peppol:pint:billing-1@ae-1', self_billed=False)

    def force_transient(self, adapter):
        self.server.fail_next_post = 503

    def force_rejection(self, adapter):
        self.server.fail_next_post = 422

    def assertCode(self, code, call, *args):
        with self.assertRaises(contract.AdapterError) as caught:
            call(*args)
        self.assertEqual(caught.exception.code, code)


@tagged('post_install', '-at_install')
class TestDocflowContract(AdapterContractMixin, DocflowCase):

    def test_contract_an_authentic_callback_verifies_and_parses(self):
        body = event()
        self.assertTrue(self.adapter.verify_callback(signed(body), body))
        parsed, = self.adapter.parse_callback({}, body)
        self.assertEqual((parsed.kind, parsed.status), ('trigger', 'outbound'))
        self.assertEqual(parsed.asp_document_id, json.loads(body)['data']['invoiceId'])

    def test_contract_a_tampered_callback_is_refused(self):
        body = event()
        self.assertFalse(self.adapter.verify_callback(signed(body), body.replace(b'Sent', b'Paid')))

    def test_contract_a_replayed_callback_is_refused(self):
        """An old one is refused; a repeated one is the same event, which the engine stores once."""
        body = event()
        self.assertFalse(self.adapter.verify_callback(signed(body, at=time.time() - 301), body))
        self.assertFalse(self.adapter.verify_callback(signed(body, at=time.time() + 360), body))
        self.assertEqual(self.adapter.parse_callback({}, body), self.adapter.parse_callback({}, body))

    def test_contract_a_malformed_callback_is_a_classified_error_never_a_crash(self):
        for body in (b'not json', b'{}', b'[]', b'\xff\xfe', event(schemaVersion=2), event(data={}, eventId='')):
            with self.assertRaises(contract.AdapterError, msg=body):
                self.adapter.parse_callback({}, body)


@tagged('post_install', '-at_install')
class TestDocflowSending(DocflowCase):

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def test_the_exact_bytes_are_sent_once(self):
        request = self.make_request()
        self.assertEqual(self.adapter.submit(request).status, 'accepted')
        self.assertTrue(self.adapter.submit(request).duplicate)
        self.assertEqual(self.server.posted, [request.xml])

    def test_every_unclear_answer_after_the_send_is_an_unknown_outcome(self):
        for after in ('lose', 'garble', 'no-id'):
            with self.subTest(after):
                self.server.after_store = after
                request = self.make_request(key_suffix='-' + after)
                result = self.adapter.submit(request)
                self.assertEqual((result.status, result.outcome_unknown), ('failed', True))
                self.assertTrue(self.adapter.find_submission(request).duplicate, 'it is found, not sent again')
        for status in (404, 408, 409, 413, 429, 500, 502):
            with self.subTest(status):
                self.server.fail_next_post = status
                result = self.adapter.submit(self.make_request(key_suffix='-%d' % status))
                self.assertEqual((result.status, result.outcome_unknown), ('failed', True))
        self.assertEqual(len(self.server.posted), 3)

    def test_a_document_not_seen_is_never_proof_that_it_is_absent(self):
        self.assertNotIn('proof_of_absence', docflow.DocflowAdapter.CAPABILITIES)
        self.server.listed, self.server.after_store = False, 'lose'
        request = self.make_request()
        self.assertTrue(self.adapter.submit(request).outcome_unknown)
        self.assertIsNone(self.adapter.find_submission(request), 'the list does not show it, and yet it is there')
        self.assertEqual(len(self.server.documents), 1)

    def test_an_id_is_believed_only_after_the_document_is_read_back(self):
        request = self.make_request()
        self.server.xml_status = 500
        result = self.adapter.submit(request)
        self.assertEqual((result.status, result.error.code, result.outcome_unknown),
                         ('failed', 'accepted-without-id', True))

    def test_another_document_with_our_number_stops_the_send(self):
        self.server.store(ubl('INV/2026/0001', str(uuidlib.uuid4())))
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.status, result.error.code), ('failed', 'number-in-use'))
        self.assertTrue(result.outcome_unknown, 'the number is taken there: it is not free for another provider')
        self.assertFalse(result.retryable)
        self.assertFalse(self.server.posted)

    def test_a_refusal_carries_its_reason_and_a_known_number_is_no_refusal(self):
        def answer(status, message, errors):
            return HttpResponse(status, json.dumps(
                {'success': False, 'message': message, 'data': None, 'errors': errors}).encode())
        real = self.server.__call__
        for status, message, errors, outcome in (
                (422, 'Validation failed', [{'code': 'E1', 'message': 'The buyer\n TRN is wrong'}], 'rejected'),
                (400, 'Invoice number already exists', [], 'failed'),
                (422, 'Failed', ['Duplicate invoice'], 'failed'),
                (200, 'Something', [], 'failed')):
            with self.subTest(message, status=status):
                def once(method, url, headers=None, body=None):
                    if method == 'POST' and '/ubl' in url:
                        return answer(status, message, errors)
                    return real(method, url, headers, body)
                adapter = docflow.DocflowAdapter(provider_of(), self.values.get, transport=once)
                result = adapter.submit(self.make_request())
                self.assertEqual((result.status, result.outcome_unknown), (outcome, outcome == 'failed'))
                if outcome == 'rejected':
                    self.assertIn('Validation failed / The buyer TRN is wrong / E1', result.error.message)

    def test_a_longer_number_or_a_received_document_is_not_ours(self):
        self.server.store(ubl('INV/2026/00011', str(uuidlib.uuid4())))
        self.server.store(ubl('INV/2026/0001', str(uuidlib.uuid4())), direction='Incoming')
        self.assertEqual(self.adapter.submit(self.make_request()).status, 'accepted')

    def test_our_document_is_found_beyond_the_first_page(self):
        for _i in range(docflow.PAGE_SIZE + 5):
            self.server.store(ubl('INV/2026/0001-X', str(uuidlib.uuid4())))
        request = self.make_request()
        mine = self.server.store(request.xml)
        self.assertEqual(self.adapter.find_submission(request).asp_document_id, mine)

    def test_nothing_is_sent_when_the_lookup_fails(self):
        with patch.object(self.server, '_list', lambda query: HttpResponse(200, b'{"success": true, "data": []}')):
            result = self.adapter.submit(self.make_request())
        self.assertEqual((result.status, result.not_stored), ('failed', True))
        self.assertFalse(self.server.posted)

    def test_a_refused_login_sends_nothing(self):
        self.values['password'] = 'wrong'
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.error.code, result.not_stored), ('login-refused', True))
        self.assertFalse(self.server.posted)

    def test_too_large_a_document_is_never_sent(self):
        with patch.object(docflow, 'MAX_XML', 10):
            self.assertEqual(self.adapter.submit(self.make_request()).error.code, 'document-too-large')
        self.assertFalse(self.server.calls)


@tagged('post_install', '-at_install')
class TestDocflowIdentity(DocflowCase):

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def test_the_company_behind_the_login_is_proven_before_anything_else(self):
        for change, code in (({'trn': '177777777100003'}, 'company-mismatch'), ({'trn': None}, 'company-mismatch'),
                             ({'trn': TIN + '99999'}, 'company-mismatch'),
                             ({'status': 'Inactive'}, 'company-inactive')):
            with self.subTest(code=code, **change):
                docflow._TOKENS.clear()
                with patch.dict(self.server.company, change):
                    result = self.adapter.submit(self.make_request())
                self.assertEqual((result.error.code, result.not_stored), (code, True))
        self.assertFalse(self.server.posted)
        for status, code in ((403, 'company-unreadable'), (404, 'company-not-found')):
            docflow._TOKENS.clear()
            self.server.company_status = status
            self.assertCode(code, self.adapter.check_connection)

    def test_the_check_returns_the_participant_it_proved(self):
        self.assertEqual(self.adapter.check_connection(), '0235:' + TIN)
        self.server.company['networkRegistration']['participantId'] = '1777777771'
        self.assertCode('participant-mismatch', self.adapter.check_connection)
        self.server.company['networkRegistration']['status'] = 'Pending'
        self.assertIsNone(self.adapter.check_connection())

    def test_a_token_serves_one_database_connection_and_credential(self):
        self.adapter.check_connection()
        self.adapter._token()
        self.assertEqual(self.server.logins, 1)
        for other in (provider_of(provider_id=78), provider_of(database='tenantb')):
            docflow.DocflowAdapter(other, lambda name: self.values[name], transport=self.server)._token()
        self.assertEqual(self.server.logins, 3)
        self.values['email'] = 'new@example.com'
        self.adapter._token()
        self.assertEqual(self.server.logins, 4)

    def test_an_expired_token_is_renewed_for_a_read_and_the_login_answer_may_be_bare(self):
        self.server.login_envelope = False
        self.adapter.check_connection()
        self.server.expire_tokens = True
        self.assertIsNone(self.adapter.find_submission(self.make_request()))
        self.assertEqual(self.server.logins, 2)

    def test_production_needs_the_servers_own_switch(self):
        live = provider_of(environment='production')
        with patch.dict(os.environ):
            os.environ.pop(docflow.PRODUCTION_ENV, None)
            self.assertCode('production-not-enabled', docflow.DocflowAdapter, live, self.values.get)
            os.environ[docflow.PRODUCTION_ENV] = '1'
            self.assertEqual(docflow.DocflowAdapter(live, self.values.get).base, 'https://api.docflow.ae')
        self.assertCode('environment', docflow.DocflowAdapter, provider_of(environment='x'), self.values.get)
        self.assertCode('company-missing', docflow.DocflowAdapter, provider_of(company='nope'), self.values.get)


@tagged('post_install', '-at_install')
class TestDocflowStatusAndEvents(DocflowCase):

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def test_no_status_is_translated_into_a_fact_it_does_not_prove(self):
        document_id = self.adapter.submit(self.make_request()).asp_document_id
        for number, name in enumerate(docflow.STATUSES):
            self.server.documents[document_id]['status'] = number
            result = self.adapter.fetch_status(document_id)
            told, = result.events
            self.assertEqual((told.kind, told.status, result.provider_status), ('exchange', 'docflow:' + name, name))
            self.assertEqual('needs_review' in told.metadata, name in ('Rejected', 'Revoked'))
            self.assertEqual(result.awaiting_send, name in ('Draft', 'Issued'))
        for strange in (8, -1, True, 'Delivered', None):
            self.server.documents[document_id]['status'] = strange
            self.assertCode('status-malformed', self.adapter.fetch_status, document_id)

    def test_what_is_not_documented_is_refused_not_invented(self):
        self.assertEqual(docflow.DocflowAdapter.CAPABILITIES, {
            'submit_invoice', 'submit_credit_note', 'submit_self_billed', 'callbacks'})
        self.assertCode('inbound-unsupported', self.adapter.list_inbound)
        self.assertCode('inbound-unsupported', self.adapter.fetch_inbound, OTHER)
        self.assertFalse(self.server.calls)

    def test_a_signature_must_be_fresh_ours_and_of_our_company(self):
        body = event()
        self.assertTrue(self.adapter.verify_callback(signed(body, extra=',v1=' + '0' * 64), body), 'rotation')
        refused = [
            (signed(body, key=b'x' * 32), body), (signed(body, event_id='evt-2'), body), ({}, body),
            ({'X-DocFlow-Event-Id': 'evt-1', 'X-DocFlow-Signature': 't=x,v1=1'}, body),
            ({'X-DocFlow-Event-Id': 'evt-1', 'X-DocFlow-Signature': 't=\u0661,v1=\u0661'}, body),
            (signed(body, extra=',t=1'), body)]
        foreign = event(companyId=OTHER)
        refused.append((signed(foreign), foreign))
        for headers, content in refused:
            self.assertFalse(self.adapter.verify_callback(headers, content), headers)
        for secret in ('', 'not base64!', base64.b64encode(b'short').decode()):
            self.values['webhook_secret'] = secret
            self.assertFalse(self.adapter.verify_callback(signed(body), body))
        del self.values['webhook_secret']
        self.assertFalse(self.adapter.verify_callback(signed(body), body))

    def test_events_only_point_at_a_document(self):
        self.assertEqual(self.adapter.parse_callback({}, event('webhook.test', data={'invoiceId': None})), [])
        received = event('invoice.received', data={'direction': 'Incoming'})
        self.assertEqual(self.adapter.parse_callback({}, received), [])
        look, told = self.adapter.parse_callback({}, event(
            'invoice.send_failed', data={'error': {'code': 'OutcomeUnknown', 'message': 'secret text'}}))
        self.assertEqual((look.kind, told.metadata), ('trigger', {'needs_review': 'DocFlow: OutcomeUnknown'}))
        self.assertNotIn('secret text', repr(told))
        self.assertNotEqual(look.message_id, told.message_id)
