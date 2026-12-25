# -*- coding: utf-8 -*-
"""The ENGINE with the A-Cube adapter, end to end, over the scripted server: real records, real PINT-AE XML, two
isolated companies (the seller's company sends, the buyer's company receives). It follows the same steps as the sandbox
plan (docs/markdown/UAE_EINVOICING_ACUBE_SANDBOX.md) and proves the wiring, not the provider."""

import json
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing.tests.common import use_connection
from odoo.addons.ncollection_uae_einvoicing.tests.test_inbound import BUYER_TIN, SELLER_TIN, InboundCase
from odoo.addons.queue_job.tests.common import trap_jobs

from ..lib import acube
from .scripted_acube import ScriptedAcube


@tagged('post_install', '-at_install')
class TestAcubeEngine(InboundCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sender = cls.env['ncollection.einvoice.provider'].sudo().create(
            {'name': 'A-Cube (seller)', 'company_id': cls.company.id, 'adapter': 'acube',
             'nc_acube_account': 'own'})
        use_connection(cls.sender)
        fake = cls.provider  # the fixture's connection is replaced, the way a company changes its provider
        cls.provider = cls.env['ncollection.einvoice.provider'].sudo().create(
            {'name': 'A-Cube (buyer)', 'company_id': cls.tenant.id, 'adapter': 'acube', 'nc_acube_account': 'own'})
        fake.sudo().action_nc_drain()
        use_connection(cls.provider)

    def setUp(self):
        super().setUp()
        self.registry_enter_test_mode()
        acube._TOKENS.clear()
        self.addCleanup(acube._TOKENS.clear)
        self.servers = {self.sender.id: ScriptedAcube(SELLER_TIN), self.provider.id: ScriptedAcube(BUYER_TIN)}

        def adapter(_records, provider):
            return acube.AcubeAdapter(
                provider, lambda name: {'password': 'right-password'}.get(name, 'user@example.com'),
                transport=self.servers[provider.id])
        patcher = patch.object(type(self.env['ncollection.einvoice']), '_nc_adapter', adapter)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.server = self.servers[self.sender.id]

    def _queued(self, move=None, **vals):
        record = self._einvoice(move or self._invoice(), **vals)
        record.action_prepare()
        record.action_generate_xml()
        self._validated(record)
        with trap_jobs():
            record.action_submit()
        return record, record.current_submission_id

    def _run(self, submission):
        self.env.flush_all()
        submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1)})
        with trap_jobs():
            return submission._nc_job_submit()

    def _doc(self, record):
        return self.server.documents[record.asp_reference.split(':')[1]]

    def _poll(self, submission):
        with trap_jobs():
            return submission._nc_job_poll()

    def test_the_identity_is_fixed_by_the_first_use(self):
        for vals in ({'nc_acube_environment': 'production'}, {'nc_acube_account': 'platform'}, {'adapter': False},
                     {'company_id': self._company('Elsewhere LLC', tin='1456789012').id}):
            with self.assertRaises(UserError, msg=str(vals)), self.env.cr.savepoint():
                self.sender.write(vals)
            self.sender.invalidate_recordset()
        self.assertEqual(self.sender._nc_environment(), 'acube:sandbox')

    def test_a_connection_being_prepared_may_still_change(self):
        draft = self.env['ncollection.einvoice.provider'].create(
            {'name': 'Next', 'company_id': self.company.id, 'adapter': 'acube'})
        draft.sudo().write({'state': 'verified', 'nc_inbound_cursor': '{"invoices": "2026-12-01T00:00:00+00:00"}'})
        draft.action_nc_approve()
        draft.write({'nc_acube_account': 'own'})
        self.assertEqual((draft.nc_link_state, draft.state), ('staged', 'configured'), 'checked and approved anew')
        draft.write({'nc_acube_environment': 'production'})
        self.assertFalse(draft.nc_inbound_cursor, 'a position in the sandbox list is not one in production')

    def test_sandbox_and_production_never_meet_in_one_company(self):
        record, submission = self._queued()
        self._run(submission)
        production = {'name': 'Real', 'adapter': 'acube', 'nc_acube_environment': 'production'}
        Provider = self.env['ncollection.einvoice.provider']
        sender = Provider.create(dict(production, company_id=self.company.id))
        self.assertTrue(sender._nc_other_environment(), 'it sent test documents')
        mine = 'invoices:' + self.servers[self.provider.id].receive(
            record.invoice_number, record.xml_attachment_id.raw, BUYER_TIN, SELLER_TIN)
        with trap_jobs():
            self.env['ncollection.einvoice.inbound']._nc_job_fetch(self.provider.id, mine)
        self.assertEqual(self.provider.nc_inbound_environment, 'acube:sandbox')
        receiver = Provider.create(dict(production, company_id=self.tenant.id))
        self.assertTrue(receiver._nc_other_environment(), 'it received test documents')
        for connection in (sender, receiver):
            connection.sudo().state = 'verified'
            with self.assertRaises(UserError), self.env.cr.savepoint():
                connection.action_nc_approve()

    def test_an_invoice_from_sending_to_its_final_states(self):
        record, submission = self._queued()
        self.assertEqual(self._run(submission), 'accepted', submission.error_code)
        doc = self._doc(record)
        self.assertIn(record.uuid.encode(), doc['xml'], 'our UUID is in the document A-Cube holds')
        self.assertEqual(doc['xml'], record.xml_attachment_id.raw, 'byte for byte the archived XML')
        self._poll(submission)
        self.assertEqual((record.exchange_state, record.mls_state, record.fta_state), ('pending',) * 3)
        doc['status'] = 'delivery_failed'
        self._poll(submission)
        self.assertEqual((record.exchange_state, record.needs_correction), ('retrying', False))
        doc.update(status='accepted', tdd=b'<TaxDataDocument/>')
        self._poll(submission)
        self.assertEqual((record.exchange_state, record.mls_state, record.fta_state),
                         ('delivered', 'accepted', 'tdd_available'))
        self.assertTrue(record.tdd_reference)
        self.assertTrue(submission.next_poll_at, 'the tax authority has not answered yet')
        doc['reportingStatus'] = 'rejected'
        self._poll(submission)
        self.assertEqual((record.fta_state, record.needs_correction), ('report_failed', False))
        doc['reportingStatus'] = 'accepted'  # A-Cube reported it again
        self._poll(submission)
        self.assertEqual(record.fta_state, 'reported')
        self.assertFalse(record.fta_reference)
        self.assertFalse(submission.next_poll_at, 'nothing more can come')
        self.assertEqual(len(self.server.posted), 1)

    def test_nothing_is_sent_while_the_company_switch_is_off(self):
        _record, submission = self._queued()
        self.config.write({'enabled': False})
        Sub = self.env['ncollection.einvoice.submission']
        submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(minutes=1)})
        with trap_jobs() as trap:
            Sub._nc_cron_enqueue_due()
        trap.assert_jobs_count(0, only=submission._nc_job_submit)
        self.assertEqual(self._run(submission), 'switched off')
        self.assertEqual((submission.state, submission.attempt_count, len(self.server.posted)), ('queued', 0, 0))
        self.config.write({'enabled': True})
        with trap_jobs() as trap:
            Sub._nc_cron_enqueue_due()
        trap.assert_jobs_count(1, only=submission._nc_job_submit)
        self.assertEqual(self._run(submission), 'accepted')

    def test_a_credit_note_goes_to_its_own_collection(self):
        original = self._invoice()
        refund = self._invoice(move_type='out_refund', reversed_entry_id=original.id)
        record, submission = self._queued(refund, credit_reason='DL8.61.1.E')
        self.assertEqual(self._run(submission), 'accepted', submission.error_code)
        self.assertTrue(record.asp_reference.startswith('credit-notes:'))
        self._doc(record)['status'] = 'accepted'
        self._poll(submission)
        self.assertEqual(record.mls_state, 'accepted')

    def test_lost_answers_never_make_a_second_fiscal_document(self):
        for fault in ('lose_next_answer', 'garble_next_answer', 'crash_after_store'):
            before = len(self.server.documents)
            record, submission = self._queued()
            setattr(self.server, fault, True)
            self.assertEqual(self._run(submission), 'retry', fault)
            self.assertTrue(submission.outcome_unknown)
            self.server.index_delay = False
            self.assertEqual(self._run(submission), 'accepted', fault)
            self.assertEqual(len(self.server.documents), before + 1, fault)
            self.assertEqual(record.submission_state, 'asp_accepted')

    def test_an_odd_answer_to_the_lookup_never_sends_again(self):
        _record, submission = self._queued()
        self.server.lose_next_answer = True
        self._run(submission)
        # past the grace period: from now on an absence would be believed
        self.env.cr.execute('UPDATE ncollection_einvoice_submission_send SET at = %s WHERE submission_id = %s',
                            (fields.Datetime.now() - timedelta(days=1), submission.id))
        with patch.object(ScriptedAcube, '_list', lambda server, collection, query: server._answer(200, {})):
            self.assertEqual((self._run(submission), submission.outcome_unknown), ('retry', True))
        self.assertEqual(len(self.server.posted), 1)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(len(self.server.posted), 1)

    def test_an_acceptance_without_an_id_stays_unknown(self):
        _record, submission = self._queued()
        answer = contract.SubmissionResult(status='accepted', correlation_id=submission.correlation_id,
                                           idempotency_key=submission.idempotency_key)
        with patch.object(acube.AcubeAdapter, 'submit', lambda adapter, request: answer):
            self.assertEqual(self._run(submission), 'retry')
        self.assertEqual((submission.outcome_unknown, submission.error_code), (True, 'accepted-without-id'))

    def test_the_account_of_a_connection_in_use_never_changes(self):
        """Not only while an outcome is unknown: every document it ever sent is answered by that account."""
        _record, submission = self._queued()
        Secret = self.env['ncollection.einvoice.secret']

        def refused():
            with self.assertRaises(UserError):
                Secret._nc_check_account_change(self.sender, 'email')
            Secret._nc_check_account_change(self.sender, 'password')  # a rotated password is the same account
        refused()
        self.server.lose_next_answer = True
        self._run(submission)
        refused()
        self.assertEqual(self._run(submission), 'accepted')
        refused()
        draft = self.env['ncollection.einvoice.provider'].create(
            {'name': 'Next', 'company_id': self.company.id, 'adapter': 'acube'})
        Secret._nc_check_account_change(draft, 'email')

    def test_a_document_not_listed_yet_is_waited_for(self):
        _record, submission = self._queued()
        self.server.lose_next_answer = self.server.index_delay = True
        self._run(submission)
        self.assertEqual((self._run(submission), submission.error_code), ('retry', 'outcome-unknown'))
        for doc in self.server.documents.values():
            doc['visible'] = True
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(len(self.server.posted), 1)

    def test_a_negative_message_level_status_is_corrected_and_sent_as_a_new_document(self):
        record, submission = self._queued()
        self._run(submission)
        refused = self._doc(record)
        refused['status'] = 'rejected'
        self._poll(submission)
        self.assertEqual((record.mls_state, record.ui_status), ('rejected', 'rejected'))
        correction = self.env['ncollection.einvoice'].browse(record.action_correct_and_resubmit()['res_id'])
        correction.action_prepare()
        correction.action_generate_xml()
        self._validated(correction)
        with trap_jobs():
            correction.action_submit()
        self.assertEqual(self._run(correction.current_submission_id), 'accepted')
        self.assertEqual(len(self.server.documents), 2)
        self.assertEqual(refused['invoiceNumber'], self._doc(correction)['invoiceNumber'])
        self.assertNotEqual(record.uuid, correction.uuid)
        self.assertNotEqual(record.asp_reference, correction.asp_reference)

    def test_a_wrong_vat_registration_can_be_corrected(self):
        record, submission = self._queued()
        refusal = contract.AdapterError(contract.ErrorCategory.REJECTED, 'trn-mismatch', 'another registration')
        with patch.object(acube.AcubeAdapter, '_check_registered_trn', side_effect=refusal):
            self.assertEqual(self._run(submission), 'rejected')
        self.assertEqual((record.submission_state, record.needs_correction, self.server.posted),
                         ('asp_rejected', True, []))
        self.assertTrue(record.action_correct_and_resubmit()['res_id'])

    def test_a_submission_that_waits_for_a_person_does_not_look_like_sending(self):
        record, submission = self._queued()
        self.assertEqual(record.ui_status, 'sending')
        submission.sudo().state = 'attention'
        self.assertEqual(record.ui_status, 'attention')

    def test_the_tax_data_is_fetched_although_the_answer_came_first(self):
        record, submission = self._queued()
        self._run(submission)
        self._doc(record).update(status='accepted', tdd=b'<TaxDataDocument/>', reportingStatus='accepted')
        self.servers[self.sender.id] = lambda method, url, headers=None, body=None, **kw: (
            acube.HttpResponse(429, b'', {'Retry-After': '7200'}) if url.endswith('/tdd')
            else self.server(method, url, headers, body, **kw))
        self._poll(submission)
        self.assertEqual((record.fta_state, record.tdd_reference), ('reported', False))
        self.assertGreater(submission.next_poll_at, fields.Datetime.now() + timedelta(minutes=110))
        self.servers[self.sender.id] = self.server
        self._poll(submission)
        self.assertTrue(record.tdd_reference)
        self.assertEqual((record.fta_state, submission.next_poll_at), ('reported', False))

    def test_a_webhook_only_makes_the_engine_read(self):
        record, submission = self._queued()
        self._run(submission)
        adapter = self.env['ncollection.einvoice']._nc_adapter(self.sender)
        body = json.dumps({'eventId': 'e', 'eventType': 'invoice.outbound', 'status': 'accepted',
                           'invoiceUuid': record.asp_reference.split(':')[1]}).encode()
        with trap_jobs() as trap:
            self.env['ncollection.einvoice.event']._nc_ingest(
                self.sender, adapter.parse_callback({}, body), 'callback')
        trap.assert_jobs_count(1, only=submission._nc_job_poll)
        self._poll(submission)
        self.assertEqual(record.mls_state, 'pending', 'the API says processed, whatever the webhook claimed')

    def test_the_other_company_receives_it_once_and_nobody_elses(self):
        record, submission = self._queued()
        self._run(submission)
        xml = record.xml_attachment_id.raw
        inbox = self.servers[self.provider.id]
        mine = 'invoices:' + inbox.receive(record.invoice_number, xml, BUYER_TIN, SELLER_TIN)
        inbox.linked.add('1999999999')  # an account with too much access
        foreign = 'invoices:' + inbox.receive('F-1', xml, '1999999999', SELLER_TIN)
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs() as trap:
            Inbound._nc_job_poll(self.provider.id)
        trap.assert_jobs_count(1, only=Inbound._nc_job_fetch)
        with trap_jobs():
            Inbound._nc_job_fetch(self.provider.id, mine)
            Inbound._nc_job_fetch(self.provider.id, mine)
            self.assertIn('not taken', Inbound._nc_job_fetch(self.provider.id, foreign))
            Inbound.sudo().search([('asp_document_id', '=', mine)])._nc_job_process()
        received = Inbound.sudo().search([('provider_id', '=', self.provider.id)])
        self.assertEqual((len(received), received.state, received.company_id), (1, 'bill_created', self.tenant))
        self.assertEqual(received.document_uuid, record.uuid, 'the UUID survives the whole way')
        self.assertEqual(len(self._bills()), 1)
        with trap_jobs() as trap:
            Inbound._nc_job_poll(self.provider.id)
        trap.assert_jobs_count(0, only=Inbound._nc_job_fetch)

    def test_the_two_companies_use_separate_logins(self):
        _record, submission = self._queued()
        self._run(submission)
        with trap_jobs():
            self.env['ncollection.einvoice.inbound']._nc_job_poll(self.provider.id)
        self.assertEqual([server.logins for server in self.servers.values()], [1, 1])
        self.assertEqual(len(acube._TOKENS), 2)
