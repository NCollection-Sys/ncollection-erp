# -*- coding: utf-8 -*-
"""The A-Cube adapter against a SCRIPTED server shaped by A-Cube's published OpenAPI document (scripted_acube.py).

These are NOT recorded provider answers: no sandbox credential exists yet (docs/markdown/UAE_EINVOICING.md §9f). The
items the contract leaves open are marked SANDBOX-VERIFY in lib/acube.py and must be proven on the real sandbox.

The engine's adapter CONTRACT SUITE runs unchanged for submission, idempotency, lookup, status and error
classification. Its signed-callback tests assume a callback whose body is the truth; A-Cube's webhooks are unsigned (a
static token only), so a callback is only a trigger and those tests are re-stated for that model."""

import hashlib
import json
import os
import secrets as pysecrets
import types
import uuid as uuidlib
from datetime import timedelta
from unittest.mock import patch

from odoo.tests import BaseCase, tagged

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing.tests.adapter_contract import AdapterContractMixin

from ..lib import acube
from .scripted_acube import CBC, ScriptedAcube, ubl

TOKEN = pysecrets.token_hex(24)  # the webhook token: random per run
OWNER_TIN, OTHER_TIN, STRANGER_TIN = '1987654321', '1345678901', '1999999999'


def provider_of(tin, database='tenanta', provider_id=4242, environment='sandbox'):
    return types.SimpleNamespace(
        id=provider_id, nc_acube_environment=environment, database=database, database_uuid='uuid-' + database[-1],
        company_id=types.SimpleNamespace(id=1, partner_id=types.SimpleNamespace(nc_tin=tin)))


class AcubeCase(BaseCase):

    def make_adapter(self):
        acube._TOKENS.clear()
        self.server = ScriptedAcube(OWNER_TIN)
        values = {'email': 'ops@example.com', 'password': 'right-password', 'webhook_token': TOKEN}

        def read(name):
            if name not in values:
                raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'secret-not-set', name)
            return values[name]
        self.values, self.read = values, read
        return acube.AcubeAdapter(provider_of(OWNER_TIN), read, transport=self.server)

    def make_request(self, key_suffix='', type_code='380', uuid=None, number=None, buyer=OTHER_TIN):
        self_billed = type_code in ('389', '261')
        seller, buyer = (OTHER_TIN, OWNER_TIN) if self_billed else (OWNER_TIN, buyer)
        xml = ubl(number or 'INV/2026/0001' + key_suffix, seller, buyer, type_code,
                  uuid or str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, 'doc' + key_suffix)))
        digest = hashlib.sha256(xml).hexdigest()
        return contract.SubmissionRequest(
            einvoice_uuid='u-1' + key_suffix, revision=1, document_kind='invoice', type_code=type_code, xml=xml,
            xml_sha256=digest, idempotency_key=contract.idempotency_key('u-1' + key_suffix, 1, digest),
            correlation_id='corr-1', seller_endpoint='0235:' + seller, buyer_endpoint='0235:' + buyer,
            customization_id='urn:peppol:pint:billing-1@ae-1', self_billed=self_billed)

    def force_transient(self, adapter):
        self.server.fail_next_post = 503

    def force_rejection(self, adapter):
        self.server.fail_next_post = 422

    def _sent(self, **kwargs):
        result = self.adapter.submit(self.make_request(**kwargs))
        self.assertEqual(result.status, 'accepted', result.error)
        return result.asp_document_id, self.server.documents[result.asp_document_id.split(':')[1]]

    def _states(self, asp_document_id):
        return [(event.kind, event.status) for event in self.adapter.fetch_status(asp_document_id, 'corr-1').events]


def webhook(event_type, uuid, **extra):
    key = 'creditNoteUuid' if event_type.startswith('credit_note') else 'invoiceUuid'
    return json.dumps(dict({'eventId': 'e-1', 'eventType': event_type, 'status': 'delivered', key: uuid},
                           **extra)).encode()


@tagged('post_install', '-at_install')
class TestAcubeContract(AdapterContractMixin, AcubeCase):
    """The engine's contract suite; its signed-callback tests are re-stated for the trigger model."""

    def test_contract_an_authentic_callback_verifies_and_parses(self):
        asp_id, _doc = self._sent()
        body = webhook('invoice.outbound', asp_id.split(':')[1])
        self.assertTrue(self.adapter.verify_callback({acube.CALLBACK_HEADER: TOKEN}, body))
        events = self.adapter.parse_callback({}, body)
        self.assertEqual([(e.kind, e.status, e.asp_document_id) for e in events], [('trigger', 'outbound', asp_id)])
        self.assertTrue(events[0].message_id)

    def test_contract_a_tampered_callback_is_refused(self):
        asp_id, _doc = self._sent()
        events = self.adapter.parse_callback({}, webhook('invoice.outbound', asp_id.split(':')[1], status='accepted'))
        self.assertEqual([e.kind for e in events], ['trigger'], 'a claimed status is never a fact')
        self.assertEqual(self._states(asp_id), [('exchange', 'acube:processed')], 'the API decides')

    def test_contract_a_replayed_callback_is_refused(self):
        asp_id, _doc = self._sent()
        body = webhook('invoice.outbound', asp_id.split(':')[1])
        first, again = self.adapter.parse_callback({}, body), self.adapter.parse_callback({}, body)
        self.assertEqual(first, again, 'a replay is the same harmless trigger')

    def test_contract_a_malformed_callback_is_a_classified_error_never_a_crash(self):
        for body in (b'not json', b'{}', b'[]', b'\xff\xfe'):
            with self.assertRaises(contract.AdapterError, msg=body):
                self.adapter.parse_callback({}, body)


@tagged('post_install', '-at_install')
class TestAcubeOutbound(AcubeCase):

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def test_the_document_goes_to_the_endpoint_of_its_kind(self):
        for code, collection in (('380', 'invoices'), ('480', 'invoices'), ('389', 'invoices'),
                                 ('381', 'credit-notes'), ('81', 'credit-notes'), ('261', 'credit-notes')):
            result = self.adapter.submit(self.make_request(key_suffix='-' + code, type_code=code))
            self.assertEqual(result.status, 'accepted', code)
            self.assertTrue(result.asp_document_id.startswith(collection + ':'), code)
            self.assertIn(('POST', acube.HOSTS['sandbox'] + '/' + collection), self.server.calls)

    def test_the_exact_xml_is_sent_and_its_uuid_survives(self):
        request = self.make_request(uuid='0f8fad5b-d9cb-469f-a165-70867728950e')
        result = self.adapter.submit(request)
        stored = self.server.documents[result.asp_document_id.split(':')[1]]['xml']
        self.assertEqual(stored, request.xml)
        self.assertEqual(self.adapter._uuid_of(stored), '0f8fad5b-d9cb-469f-a165-70867728950e')

    def test_a_changed_password_is_used_at_once(self):
        self._sent()
        self.values['password'] = 'wrong'
        with self.assertRaises(contract.AdapterError) as caught:
            self.adapter.list_inbound()
        self.assertEqual(caught.exception.code, 'login-refused', 'the token of the old password is not used')

    def test_a_document_of_another_company_is_never_sent(self):
        """The company's TIN changed, or the provider belongs to another company: nothing leaves."""
        self.adapter.provider = provider_of(STRANGER_TIN)
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.status, result.error.code, result.not_stored), ('rejected', 'owner-mismatch', True))
        self.assertEqual(self.server.posted, [])

    def test_the_token_is_reused_and_renewed_once_on_401(self):
        self._sent(key_suffix='-a')
        self._sent(key_suffix='-b')
        self.assertEqual(self.server.logins, 1, 'one login for both')
        self.server.expire_tokens = True
        self._sent(key_suffix='-c')
        self.assertEqual(self.server.logins, 2)

    def test_refused_credentials_are_an_authentication_failure(self):
        self.values['password'] = 'wrong'
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.status, result.error.category, result.outcome_unknown),
                         ('failed', contract.ErrorCategory.AUTHENTICATION, False))

    def test_an_entity_this_account_may_not_act_for_is_configuration_not_rejection(self):
        self.server.linked = {STRANGER_TIN}
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.error.category, result.error.code, result.outcome_unknown),
                         (contract.ErrorCategory.CONFIGURATION, 'legal-entity-not-found', False))

    def test_a_rejection_keeps_the_rule_code_not_the_text(self):
        for status in (400, 422):
            self.server.fail_next_post = status
            result = self.adapter.submit(self.make_request())
            self.assertEqual((result.status, result.error.code), ('rejected', 'ibr-001-ae'))
            self.assertEqual(result.error.message, 'A-Cube refused the document at x', 'the path, never the text')

    def test_a_violation_path_with_free_text_is_dropped(self):
        body = {'violations': [{'propertyPath': 'buyer name ACME LLC', 'message': 'm'}]}
        response = acube.HttpResponse(422, json.dumps(body).encode())
        self.assertEqual(acube.AcubeAdapter._violation_path(response), '')
        self.assertEqual(acube.AcubeAdapter._violation_path(acube.HttpResponse(422, b'not json')), '')

    def test_retry_after_is_honoured_and_a_throttled_send_is_certainly_not_stored(self):
        self.adapter._token()
        self.server.headers = {'Retry-After': '120'}
        self.server.fail_next_post = 429
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.error.category, result.error.retry_after, result.outcome_unknown),
                         (contract.ErrorCategory.TRANSIENT, 120, False))
        self.server.list_status = 429
        self.assertEqual(self.adapter.submit(self.make_request()).error.retry_after, 120, 'on the lookup too')

    def test_no_secret_appears_in_a_request_url(self):
        self._sent()
        for _method, url in self.server.calls:
            for secret in self.values.values():
                self.assertNotIn(secret, url)


@tagged('post_install', '-at_install')
class TestAcubeStatus(AcubeCase):

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def test_every_published_status(self):
        asp_id, doc = self._sent()
        for status, expected in (
                ('processed', [('exchange', 'acube:processed')]),
                ('sending_failed', [('exchange', 'retrying')]),
                ('delivery_failed', [('exchange', 'retrying')]),
                ('delivered', [('exchange', 'delivered')]),
                ('accepted', [('exchange', 'delivered'), ('mls', 'AP')]),
                ('rejected', [('mls', 'RE')]),
                ('withdrawn', [('exchange', 'acube:withdrawn')])):
            doc['status'] = status
            self.assertEqual(self._states(asp_id), expected, status)

    def test_a_predefined_endpoint_is_reported_never_delivered(self):
        asp_id, doc = self._sent(buyer='9900000099')
        self.assertEqual(doc['status'], 'accepted')
        self.assertEqual(self._states(asp_id), [('exchange', 'report_only'), ('mls', 'not_applicable')])

    def test_the_tdd_is_evidence_of_preparation_never_of_reporting(self):
        asp_id, doc = self._sent()
        doc['tdd'] = b'<TaxDataDocument/>'
        fta = [e for e in self.adapter.fetch_status(asp_id).events if e.kind == 'fta']
        self.assertEqual([e.status for e in fta], ['tdd_available'])
        self.assertTrue(fta[0].metadata['tdd_reference'].startswith('acube-tdd-sha256:'))

    def test_the_tax_authoritys_answer_is_taken_only_from_the_field_defined_for_it(self):
        asp_id, doc = self._sent()
        doc.update(status='accepted', tdd=b'<T/>')
        for reporting, state, settled in (('pending', [], False), ('accepted', ['reported'], True), (None, [], False),
                                          ('rejected', ['report_failed'], True), ('failed', ['report_failed'], True),
                                          ('something-new', [], False)):
            doc['reportingStatus'] = reporting
            result = self.adapter.fetch_status(asp_id)
            self.assertEqual([e.status for e in result.events if e.kind == 'fta'], ['tdd_available'] + state)
            self.assertEqual(result.settled, settled, reporting)
        del doc['reportingStatus']
        self.assertTrue(self.adapter.fetch_status(asp_id).settled, 'an answer without the field promises nothing more')

    def test_a_tax_data_webhook_is_a_trigger_for_its_document(self):
        uuid = '01a0c453-5398-728c-8b10-84dd471cd797'
        for body, expected in (
                ({'eventType': 'tax_data_document.outbound', 'creditNoteUuid': uuid}, ['credit-notes:' + uuid]),
                ({'eventType': 'tax_data_document.outbound', 'invoiceUuid': uuid}, ['invoices:' + uuid]),
                ({'eventType': 'message_level_status.inbound', 'taxDataDocumentUuid': uuid}, [])):
            events = self.adapter.parse_callback({}, json.dumps(dict(body, eventId='1', status='delivered')).encode())
            self.assertEqual([(e.kind, e.asp_document_id) for e in events], [('trigger', d) for d in expected])

    def test_polling_ends_only_when_nothing_more_can_come(self):
        asp_id, doc = self._sent()
        doc['status'] = 'rejected'
        self.assertFalse(self.adapter.fetch_status(asp_id).settled, 'refused by the buyer, no FTA answer yet')
        doc['reportingStatus'] = 'accepted'
        for status, tdd, settled in (('processed', b'<T/>', False), ('delivered', b'<T/>', False),
                                     ('accepted', None, False), ('accepted', b'<T/>', True), ('rejected', None, True)):
            doc.update(status=status, tdd=tdd)
            self.assertEqual(self.adapter.fetch_status(asp_id).settled, settled, (status, tdd))

    def test_an_answer_about_another_company_is_refused(self):
        asp_id, doc = self._sent()
        doc['ownerFiscalId'] = STRANGER_TIN
        self.server.linked.add(STRANGER_TIN)
        with self.assertRaises(contract.AdapterError) as caught:
            self.adapter.fetch_status(asp_id)
        self.assertEqual(caught.exception.code, 'not-ours')


@tagged('post_install', '-at_install')
class TestAcubeScope(AcubeCase):
    """One tenant, one legal entity: credentials that reach further are refused before they are used."""

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def test_the_main_account_of_the_platform_is_refused(self):
        for entities in ([OWNER_TIN, STRANGER_TIN], [STRANGER_TIN], []):
            self.server.legal_entities = entities
            with self.assertRaises(contract.AdapterError) as caught:
                self.adapter._token()
            self.assertEqual((caught.exception.category, caught.exception.code),
                             (contract.ErrorCategory.CONFIGURATION, 'account-scope'))
            self.assertFalse(acube._TOKENS, 'the token is not kept')
            self.assertEqual(self.adapter.submit(self.make_request()).status, 'failed')
        self.assertEqual(self.server.posted, [])

    def test_a_customers_own_account_with_its_one_entity_is_accepted(self):
        self.server.legal_entities = [OWNER_TIN]
        self._sent()

    def test_an_unreadable_scope_is_not_trusted(self):
        original = self.server.__call__

        def broken(method, url, headers=None, body=None, timeout=None):
            if '/legal-entities' in url:
                return acube.HttpResponse(500, b'')
            return original(method, url, headers, body, timeout)
        self.adapter.transport = broken
        with self.assertRaises(contract.AdapterError) as caught:
            self.adapter._token()
        self.assertTrue(caught.exception.retryable)

    def test_two_tenants_never_share_a_token(self):
        self._sent(key_suffix='-a')
        # another tenant database whose provider record has the SAME id
        other = acube.AcubeAdapter(provider_of(OWNER_TIN, database='tenantb'), self.read, transport=self.server)
        other.submit(self.make_request(key_suffix='-b'))
        self.assertEqual(self.server.logins, 2, 'the second tenant logs in itself')
        self.assertEqual(len(acube._TOKENS), 2, 'one token per tenant database')

    def test_the_host_is_never_taken_from_configuration(self):
        with self.assertRaises(contract.AdapterError):
            acube.AcubeAdapter(provider_of(OWNER_TIN, environment='http://evil.example'), self.read)

    def test_production_needs_the_server_operators_switch(self):
        production = provider_of(OWNER_TIN, environment='production')
        with patch.dict(os.environ):
            os.environ.pop(acube.PRODUCTION_ENV, None)
            with self.assertRaises(contract.AdapterError) as caught:
                acube.AcubeAdapter(production, self.read)
            self.assertEqual(caught.exception.code, 'production-not-enabled')
            os.environ[acube.PRODUCTION_ENV] = '1'
            self.assertEqual(acube.AcubeAdapter(production, self.read).base, acube.HOSTS['production'])


@tagged('post_install', '-at_install')
class TestAcubeCallbacks(AcubeCase):

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()
        self.uuid = str(uuidlib.uuid4())

    def test_only_the_configured_token_verifies(self):
        body = webhook('invoice.outbound', self.uuid)
        self.assertTrue(self.adapter.verify_callback({acube.CALLBACK_HEADER: TOKEN}, body))
        self.assertTrue(self.adapter.verify_callback({acube.CALLBACK_HEADER.lower(): TOKEN}, body))
        for headers in ({}, {acube.CALLBACK_HEADER: TOKEN[:-1]}, {acube.CALLBACK_HEADER: ''}, {'X-Other': TOKEN}):
            self.assertFalse(self.adapter.verify_callback(headers, body))

    def test_a_short_or_missing_token_never_verifies(self):
        body = webhook('invoice.outbound', self.uuid)
        self.values['webhook_token'] = 'short'
        self.assertFalse(self.adapter.verify_callback({acube.CALLBACK_HEADER: 'short'}, body))
        del self.values['webhook_token']
        self.assertFalse(self.adapter.verify_callback({acube.CALLBACK_HEADER: TOKEN}, body))

    def test_every_event_names_its_document_and_calls_nothing(self):
        for event_type, expected in (
                ('invoice.outbound', ('outbound', 'invoices:')),
                ('credit_note.outbound', ('outbound', 'credit-notes:')),
                ('invoice.inbound', ('inbound', 'invoices:')),
                ('credit_note.inbound', ('inbound', 'credit-notes:'))):
            event, = self.adapter.parse_callback({}, webhook(event_type, self.uuid))
            self.assertEqual((event.kind, event.status, event.asp_document_id),
                             ('trigger', expected[0], expected[1] + self.uuid))
        self.assertEqual(self.server.calls, [], 'an unauthenticated body never makes the server call out')

    def test_webhooks_created_before_the_change_still_work(self):
        for document_type, collection in (('invoice', 'invoices'), ('credit-note', 'credit-notes'),
                                          ('self-billed-credit-note', 'credit-notes')):
            body = json.dumps({'event': 'document.received', 'documentId': self.uuid, 'documentNumber': 'X',
                               'documentType': document_type, 'status': 'received'}).encode()
            event, = self.adapter.parse_callback({}, body)
            self.assertEqual((event.status, event.asp_document_id), ('inbound', '%s:%s' % (collection, self.uuid)))

    def test_malformed_callbacks_are_classified_never_a_crash(self):
        for body in (webhook('invoice.outbound', '../legal-entities'), webhook('invoice.outbound', ''),
                     webhook('invoice.outbound', 'x' * 65)):
            with self.assertRaises(contract.AdapterError, msg=body):
                self.adapter.parse_callback({}, body)

    def test_an_unknown_event_type_changes_nothing(self):
        self.assertEqual(self.adapter.parse_callback({}, webhook('invoice.archived', self.uuid)), [])


@tagged('post_install', '-at_install')
class TestAcubeDuplicates(AcubeCase):
    """A-Cube has no idempotency key: the adapter proves a duplicate by OUR cbc:UUID in the stored document, and it
    never POSTs when that proof cannot be made."""

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def test_every_lost_answer_is_unknown_and_the_document_is_found_again(self):
        for code in ('380', '381', '389', '261'):
            for fault in ('lose_next_answer', 'garble_next_answer', 'crash_after_store'):
                request = self.make_request(key_suffix='-%s-%s' % (code, fault), type_code=code)
                before = len(self.server.documents)
                setattr(self.server, fault, True)
                first = self.adapter.submit(request)
                self.assertEqual((first.status, first.outcome_unknown), ('failed', True), (code, fault))
                self.assertEqual(len(self.server.documents), before + 1, 'A-Cube DID store it')
                self.assertEqual(self.adapter.find_submission(request).duplicate, True)
                again = self.adapter.submit(request)
                self.assertEqual((again.status, again.duplicate), ('accepted', True))
                self.assertEqual(len(self.server.documents), before + 1, 'no second document')

    def test_a_number_that_is_part_of_another_is_not_a_match(self):
        self._sent(number='INV-10')
        self.assertIsNone(self.adapter.find_submission(self.make_request(number='INV-1')))

    def test_the_same_number_with_another_uuid_is_not_a_duplicate(self):
        """The correction of a refused document: same number, a new UUID."""
        self._sent(uuid=str(uuidlib.uuid4()), number='INV-7')
        other = self.adapter.submit(self.make_request(key_suffix='-r2', uuid=str(uuidlib.uuid4()), number='INV-7'))
        self.assertFalse(other.duplicate, 'a number alone never suppresses a legitimate document')
        self.assertEqual(len(self.server.documents), 2)

    def test_the_same_number_for_another_recipient_is_not_a_duplicate(self):
        self._sent(uuid=str(uuidlib.uuid4()), number='INV-8')
        again = self.adapter.submit(self.make_request(key_suffix='-x', uuid=str(uuidlib.uuid4()), number='INV-8',
                                                      buyer=STRANGER_TIN))
        self.assertFalse(again.duplicate)

    def test_the_match_is_found_behind_other_documents_and_pages(self):
        request = self.make_request(number='INV-9')
        asp_id = self.adapter.submit(request).asp_document_id
        for index in range(acube.PAGE_SIZE + 20):
            self.server.store('invoices', 'INV-9%03d' % index, b'<x/>', OWNER_TIN, OTHER_TIN)
        self.assertEqual(self.adapter.find_submission(request).asp_document_id, asp_id)

    def test_a_list_that_leaves_fields_out_is_not_an_absence(self):
        request = self.make_request(number='INV-10')
        asp_id = self.adapter.submit(request).asp_document_id
        row = self.server.documents[asp_id.split(':')[1]]
        for missing in ('documentTypeCode', 'recipient'):
            row.pop(missing, None)
        self.assertEqual(self.adapter.find_submission(request).asp_document_id, asp_id)

    def test_a_check_that_cannot_be_completed_never_sends(self):
        for list_status, source_status in ((503, 200), (200, 503)):
            self.server.documents.clear()
            self.server.store('invoices', 'INV/2026/0001', b'<x/>', OWNER_TIN, OTHER_TIN)
            self.server.list_status, self.server.source_status = list_status, source_status
            result = self.adapter.submit(self.make_request())
            self.assertEqual((result.error.code, result.retryable, result.outcome_unknown),
                             ('duplicate-check-inconclusive', True, False))
            with self.assertRaises(contract.AdapterError):
                self.adapter.find_submission(self.make_request())
        self.assertEqual(self.server.posted, [])

    def test_an_answer_that_is_not_understood_is_never_an_absence(self):
        """A-Cube stored the document and the answer was lost; then the list or the source answers 200 with something
        else. Each of these was once read as "not there" and the invoice was POSTed a second time."""
        request = self.make_request(number='INV-11')
        asp_id = self.adapter.submit(request).asp_document_id
        row = self.server.documents[asp_id.split(':')[1]]
        public, xml = self.server._public(row), row['xml']
        answers = [('list', json.dumps(body).encode()) for body in (
            {}, None, {'detail': 'try later'}, {'data': [public]}, ['stored'], {'member': None})]
        answers += [('list', b'<html/>'), ('source', b''), ('source', b'<html><p></html>'), ('source', b'<a/>')]
        real = self.adapter.transport
        for target, body in answers:
            def altered(method, url, headers=None, data=None, timeout=None, target=target, body=body):
                answer = real(method, url, headers, data)
                is_source = url.endswith('/source')
                hit = method == 'GET' and (is_source if target == 'source' else '?' in url)
                return acube.HttpResponse(200, body) if hit else answer
            with patch.object(self.adapter, 'transport', altered), self.subTest(target=target, body=body):
                with self.assertRaises(contract.AdapterError) as caught:
                    self.adapter.find_submission(request)
                self.assertTrue(caught.exception.retryable)
                self.assertEqual(self.adapter.submit(request).status, 'failed')
        self.assertEqual(len(self.server.posted), 1, 'never a second document')
        uuid = self.adapter._uuid_of(xml)
        row['xml'] = xml.replace(uuid.encode(), uuid.upper().encode())
        self.assertEqual(self.adapter.find_submission(request).asp_document_id, asp_id, 'a UUID in upper case')
        row['documentTypeCode'] = 'INVOICE'
        row['recipient'] = {'identifier': 'AE-' + OTHER_TIN}
        self.assertEqual(self.adapter.find_submission(request).asp_document_id, asp_id, 'fields written differently')

    def test_a_server_with_smaller_pages_hides_nothing(self):
        request = self.make_request(number='INV-12')
        asp_id = self.adapter.submit(request).asp_document_id
        for _index in range(7):
            self.server.store('invoices', 'INV-12', b'<a xmlns:c="%s"><c:UUID>other</c:UUID></a>'
                              % CBC.encode(), OWNER_TIN, OTHER_TIN)
        with patch.object(self.server, 'page_cap', 3):
            self.assertEqual(self.adapter.find_submission(request).asp_document_id, asp_id)

    def test_refused_credentials_during_the_check_need_a_person(self):
        self.server.list_status = 403
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.error.category, result.outcome_unknown, self.server.posted),
                         (contract.ErrorCategory.AUTHENTICATION, False, []))

    def test_an_oversized_provider_answer_is_refused(self):
        import requests

        class Huge:
            status_code, headers = 200, {}

            def iter_content(self, size):
                for _ in range(acube.MAX_RESPONSE_BYTES // 65536 + 2):
                    yield b'a' * 65536

            def close(self):
                pass
        seen = {}

        def fake_request(*args, **kwargs):
            seen.update(kwargs)
            return Huge()
        with patch.object(requests, 'request', fake_request), self.assertRaises(contract.AdapterError) as caught:
            acube.requests_transport('GET', acube.HOSTS['sandbox'] + '/invoices')
        self.assertEqual(caught.exception.code, 'response-too-large')
        self.assertEqual((seen['verify'], seen['allow_redirects']), (True, False))


@tagged('post_install', '-at_install')
class TestAcubeInbound(AcubeCase):

    def setUp(self):
        super().setUp()
        self.adapter = self.make_adapter()

    def _receive(self, number, collection='invoices', owner=OWNER_TIN, **extra):
        uuid = self.server.receive(number, ubl(number, OTHER_TIN, owner), owner, OTHER_TIN, collection, **extra)
        return '%s:%s' % (collection, uuid)

    def test_invoices_and_credit_notes_are_both_listed_and_fetched(self):
        credit, invoice = self._receive('CN-1', 'credit-notes'), self._receive('S-1')
        self._sent()
        ids, cursor = self.adapter.list_inbound()
        self.assertEqual(ids, [invoice, credit], 'our own outgoing document is not among them; invoices first')
        self.assertEqual(set(json.loads(cursor)), {'invoices', 'credit-notes'})
        document = self.adapter.fetch_inbound(invoice)
        self.assertEqual(document.xml, ubl('S-1', OTHER_TIN, OWNER_TIN))
        self.assertEqual((document.sender_endpoint, document.receiver_endpoint),
                         ('0235:' + OTHER_TIN, '0235:' + OWNER_TIN))

    def test_every_page_is_read(self):
        expected = {self._receive('S-%03d' % index) for index in range(acube.PAGE_SIZE * 2 + 1)}
        ids, _cursor = self.adapter.list_inbound()
        self.assertEqual(set(ids), expected)
        self.assertEqual(len(ids), len(expected))

    def test_exactly_one_full_page_is_complete(self):
        expected = {self._receive('S-%03d' % index) for index in range(acube.PAGE_SIZE)}
        self.assertEqual(set(self.adapter.list_inbound()[0]), expected)

    def test_documents_arriving_while_pages_are_read_hide_nothing(self):
        expected = {self._receive('S-%03d' % index) for index in range(acube.PAGE_SIZE + 10)}
        late = []

        def arrive(collection, page):
            if collection == 'invoices' and page == 1 and not late:
                late.extend(self._receive('LATE-%d' % index) for index in range(5))
        self.server.on_list = arrive
        first, cursor = self.adapter.list_inbound()
        self.assertTrue(expected <= set(first), 'a shifted page shows something twice, never hides it')
        self.assertTrue(set(late) <= set(self.adapter.list_inbound(cursor)[0]), 'the next poll has the late ones')

    def test_a_document_that_becomes_visible_late_is_not_skipped(self):
        self.server.index_delay = True
        slow = self._receive('SLOW')
        self.server.index_delay = False
        fast = self._receive('FAST')
        ids, cursor = self.adapter.list_inbound()
        self.assertEqual(ids, [fast])
        self.server.documents[slow.split(':')[1]]['visible'] = True
        self.assertIn(slow, self.adapter.list_inbound(cursor)[0], 'older than the cursor, inside the overlap')

    def test_the_window_moves_so_old_documents_are_not_listed_for_ever(self):
        old = self._receive('OLD')
        self.server.clock += acube.INBOUND_OVERLAP + timedelta(days=1)
        new = self._receive('NEW')
        _ids, cursor = self.adapter.list_inbound()
        self.assertEqual(self.adapter.list_inbound(cursor)[0], [new])
        self.assertNotEqual(old, new)

    def test_a_failure_on_a_later_page_gives_no_cursor(self):
        for index in range(acube.PAGE_SIZE + 1):
            self._receive('S-%03d' % index)

        def break_list(collection, page):
            self.server.list_status = 503
        self.server.on_list = break_list
        with self.assertRaises(contract.AdapterError):
            self.adapter.list_inbound()

    def test_an_unreadable_or_old_cursor_reads_everything_again(self):
        expected = self._receive('S-1')
        for cursor in ('1,1', 'not json', '[]', '{"invoices": "yesterday"}', '7'):
            self.assertEqual(self.adapter.list_inbound(cursor)[0], [expected], cursor)

    def test_another_companys_document_is_neither_listed_nor_fetched(self):
        """Even when the account can see it (a sub-account given too much access)."""
        self.server.linked.add(STRANGER_TIN)
        foreign = self._receive('F-1', owner=STRANGER_TIN)
        self.assertEqual(self.adapter.list_inbound()[0], [])
        self.assertTrue(all('tin=' + OWNER_TIN in url for method, url in self.server.calls
                            if method == 'GET' and '/legal-entities' not in url))
        with self.assertRaises(contract.AdapterError) as caught:
            self.adapter.fetch_inbound(foreign)
        self.assertEqual(caught.exception.code, 'not-ours')

    def test_an_outgoing_document_is_never_fetched_as_inbound(self):
        asp_id, _doc = self._sent()
        with self.assertRaises(contract.AdapterError):
            self.adapter.fetch_inbound(asp_id)

    def test_an_oversized_document_is_refused_before_archiving(self):
        big = b'<x>' + b'a' * (acube.MAX_INBOUND_BYTES + 1) + b'</x>'
        uuid = self.server.receive('BIG', big, OWNER_TIN, OTHER_TIN)
        with self.assertRaises(contract.AdapterError) as caught:
            self.adapter.fetch_inbound('invoices:' + uuid)
        self.assertEqual(caught.exception.code, 'inbound-too-large')
