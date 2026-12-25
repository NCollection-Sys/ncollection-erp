# -*- coding: utf-8 -*-
"""No duplicate fiscal document, and no dead end after a refusal (models/transport.py, models/correction.py).

An unknown outcome (a lost answer, a 5xx, a worker killed mid-send) is resolved by ASKING the provider, never by
sending again; a refused document is corrected by a NEW revision while the refused one stays exactly as it was sent."""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.queue_job.tests.common import trap_jobs

from ..lib import adapter_contract as contract
from ..lib import backoff, spec
from ..models import transport
from . import fake_adapter
from .test_transport import TimeoutAfterSend, TransportCase


class NoKeyAdapter(fake_adapter.FakeAdapter):
    """A provider that IGNORES the idempotency key: every submit creates a document (A-Cube's published behaviour).
    ``faults`` is what happens to each send: 'lost' stored, no answer; 'down' nothing stored, no answer."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.faults = []
        self.lookup_error = None
        self.hidden = False  # stored, but the provider's list does not show it yet

    def submit(self, request):
        fault = self.faults.pop(0) if self.faults else None
        lost = contract.SubmissionResult(status='failed', correlation_id=request.correlation_id,
                                         idempotency_key=request.idempotency_key,
                                         error=self.classify_error(exception=TimeoutError()))
        if fault == 'down':
            self.calls += 1
            return lost
        self.by_key.pop(request.idempotency_key, None)
        result = super().submit(request)
        return lost if fault == 'lost' else result

    def find_submission(self, request):
        if self.lookup_error:
            raise self.lookup_error
        found = super().find_submission(request)
        return None if self.hidden else found


class CorrectionCase(TransportCase):

    def setUp(self):
        super().setUp()
        self.adapter = self._make_adapter(NoKeyAdapter)

    def _queued(self):
        record = self._validated_einvoice()
        submission, _trap = self._submit(record)
        return record, submission

    def _due(self, submission):
        submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1)})

    def _age_intents(self, submission, minutes=20):
        self.env.cr.execute('UPDATE ncollection_einvoice_submission_send SET at = %s WHERE submission_id = %s',
                            (fields.Datetime.now() - timedelta(minutes=minutes), submission.id))

    def _open_intents(self, submission):
        self.env.invalidate_all()
        return self.env['ncollection.einvoice.submission.send'].sudo().search_count(
            [('submission_id', '=', submission.id), ('cleared_at', '=', False)])


@tagged('post_install', '-at_install')
class TestNoDuplicates(CorrectionCase):

    def test_a_lost_answer_is_recovered_not_sent_again(self):
        record, submission = self._queued()
        self.adapter.faults = ['lost']
        self.assertEqual(self._run(submission), 'retry')
        self.assertTrue(submission.outcome_unknown)
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual((self.adapter.calls, len(self.adapter.documents)), (1, 1), 'ONE send, ONE fiscal document')
        self.assertEqual(record.submission_state, 'asp_accepted')
        self.assertFalse(submission.outcome_unknown)

    def test_a_killed_worker_leaves_proof_and_the_next_one_asks_first(self):
        """The provider stored the document and the worker died: the job's own transaction is rolled back, so the
        submission looks untouched. The committed intent is what prevents the second send."""
        record, submission = self._queued()

        class Killed(BaseException):
            pass

        original = self.adapter.submit

        def die(request):
            original(request)
            raise Killed()
        self.adapter.submit = die
        with self.assertRaises(Killed), self.env.cr.savepoint(flush=False), \
                patch.object(type(submission.env['ncollection.einvoice.submission.send']), '_nc_open',
                             lambda sends, sub, number: None):
            self._run(submission)
        del self.adapter.submit
        self.env.invalidate_all()
        # the savepoint rolled everything back, like the dead worker's transaction; only the committed intent remains
        self.env['ncollection.einvoice.submission.send'].sudo().create({'submission_id': submission.id, 'number': 1})
        self.assertEqual((submission.state, submission.attempt_count), ('queued', 0))
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(len(self.adapter.documents), 1)
        self.assertEqual(self.adapter.calls, 1)

    def test_the_intent_is_committed_before_the_provider_is_called(self):
        _record, submission = self._queued()
        seen = []
        original = self.adapter.submit

        def spy(request):
            seen.append(self._open_intents(submission))
            return original(request)
        self.adapter.submit = spy
        self._run(submission)
        self.assertEqual(seen, [1])

    def test_nothing_is_sent_when_the_intent_cannot_be_recorded(self):
        _record, submission = self._queued()

        def fail(sends, sub, number):
            raise RuntimeError('no connection left')
        with patch.object(type(self.env['ncollection.einvoice.submission.send']), '_nc_open', fail), \
                mute_logger('odoo.addons.ncollection_uae_einvoicing.models.transport'):
            self.assertEqual(self._run(submission), 'retry')
        self.assertEqual(self.adapter.calls, 0)
        self.assertFalse(submission.outcome_unknown)

    def test_an_absence_is_not_trusted_too_early(self):
        """The provider stored it but does not list it yet: a second send now would be a duplicate."""
        _record, submission = self._queued()
        self.adapter.faults, self.adapter.hidden = ['lost'], True
        self._run(submission)
        self._due(submission)
        self.assertEqual(self._run(submission), 'retry')
        self.assertEqual((self.adapter.calls, submission.error_code), (1, 'outcome-unknown'))
        self.assertGreater(submission.next_attempt_at, fields.Datetime.now() + timedelta(minutes=10))
        self.adapter.hidden = False
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(len(self.adapter.documents), 1)

    def test_a_proven_absence_after_the_grace_is_sent_again(self):
        _record, submission = self._queued()
        self.adapter.faults = ['down']
        self._run(submission)
        self._age_intents(submission)
        self._due(submission)
        self.assertEqual(self._run(submission), 'retry', 'one negative answer is not proof')
        self.assertEqual((self.adapter.calls, submission.absence_checks), (1, 1))
        submission.sudo().absence_checked_at = fields.Datetime.now() - timedelta(minutes=6)
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual((self.adapter.calls, len(self.adapter.documents)), (2, 1))

    def test_a_lookup_that_fails_never_sends_and_never_declares_failure(self):
        record, submission = self._queued()
        self.adapter.faults = ['lost']
        self._run(submission)
        self._age_intents(submission, minutes=600)
        self.adapter.lookup_error = contract.AdapterError(contract.ErrorCategory.TRANSIENT, '503', 'down', 503)
        for _attempt in range(backoff.MAX_ATTEMPTS):
            if submission.state == 'attention':
                break
            self._due(submission)
            outcome = self._run(submission)
        self.assertEqual((outcome, submission.state), ('attention', 'attention'))
        self.assertTrue(submission.outcome_unknown)
        self.assertEqual(self.adapter.calls, 1)
        self.assertFalse(record.needs_correction, 'it may exist at the ASP: no second fiscal document')
        with self.assertRaises(UserError):
            record.action_correct_and_resubmit()
        with self.assertRaises(UserError):
            record.move_id.button_draft()
        # a manager restarts it once the provider answers again: it is still asked first
        self.adapter.lookup_error = None
        manager = self._user('einv_dup_manager', ['ncollection_uae_einvoicing.group_einvoice_manager'])
        with trap_jobs():
            record.with_user(manager).action_retry_submission()
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(self.adapter.calls, 1)

    def test_refused_credentials_during_the_lookup_keep_the_outcome_unknown(self):
        _record, submission = self._queued()
        self.adapter.faults = ['lost']
        self._run(submission)
        self.adapter.lookup_error = contract.AdapterError(contract.ErrorCategory.AUTHENTICATION, '401', 'no', 401)
        self._due(submission)
        self.assertEqual(self._run(submission), 'attention')
        self.assertTrue(submission.outcome_unknown)
        self.assertEqual(self._open_intents(submission), 1)

    def test_a_provider_without_a_lookup_waits_for_a_person(self):
        _record, submission = self._queued()
        self.adapter.faults = ['lost']
        self._run(submission)
        self.adapter.find_submission = lambda request: contract.AdapterBase.find_submission(self.adapter, request)
        self._age_intents(submission)
        self._due(submission)
        self.assertEqual(self._run(submission), 'attention')
        self.assertEqual(self.adapter.calls, 1)

    def test_a_certain_refusal_closes_the_intent(self):
        _record, submission = self._queued()
        self.adapter.submit = lambda request: contract.SubmissionResult(
            status='failed', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            error=contract.AdapterError(contract.ErrorCategory.TRANSIENT, '429', 'throttled', 429, retry_after=7200),
            not_stored=True)
        self.assertEqual(self._run(submission), 'retry')
        self.assertEqual(self._open_intents(submission), 0)
        self.assertGreaterEqual(submission.next_attempt_at, fields.Datetime.now() + timedelta(seconds=7190),
                                'Retry-After is honoured')

    def test_intents_are_not_writable_by_users(self):
        _record, submission = self._queued()
        self._run(submission)
        self.env.invalidate_all()
        manager = self._user('einv_intent_manager', ['ncollection_uae_einvoicing.group_einvoice_manager'])
        intents = self.env['ncollection.einvoice.submission.send'].with_user(manager).search([])
        self.assertTrue(intents, 'visible as evidence')
        for action in (lambda: intents[0].write({'cleared_at': fields.Datetime.now()}), lambda: intents[0].unlink(),
                       lambda: intents.create({'submission_id': submission.id})):
            with self.assertRaises(UserError):  # an AccessError is one
                action()

    def test_the_key_honouring_provider_still_recovers(self):
        self.adapter = self._make_adapter(TimeoutAfterSend)
        _record, submission = self._queued()
        self._run(submission)
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(len(self.adapter.documents), 1)


@tagged('post_install', '-at_install')
class TestCorrection(CorrectionCase):

    def _refused_by_asp(self):
        record, submission = self._queued()
        self.adapter.fail_next = 'rejected'
        self.assertEqual(self._run(submission), 'rejected')
        return record

    def _mls(self, submission, status, message='m-1'):
        with trap_jobs():
            self.env['ncollection.einvoice.event']._nc_ingest(self.provider, [contract.CallbackEvent(
                kind='mls', status=status, correlation_id=submission.correlation_id,
                asp_document_id=submission.asp_document_id, occurred_at=None, message_id=message)], 'poll')

    def _correct(self, record):
        return self.env['ncollection.einvoice'].browse(record.action_correct_and_resubmit()['res_id'])

    def test_a_refused_document_is_corrected_by_a_new_revision_and_kept_unchanged(self):
        record = self._refused_by_asp()
        self.assertTrue(record.needs_correction)
        self.assertEqual(record.ui_status, 'rejected')
        kept = (record.uuid, record.xml_sha256, record.xml_attachment_id.raw, record.submission_state,
                record.validation_ids.ids, record.invoice_number)
        events = len(record.history_ids)
        correction = self._correct(record)
        self.assertEqual((correction.revision, correction.supersedes_id, record.superseded_by_id),
                         (2, record, correction))
        self.assertNotEqual(correction.uuid, record.uuid)
        self.assertEqual((correction.submission_state, correction.local_state), ('not_submitted', 'draft'))
        self.assertEqual(kept, (record.uuid, record.xml_sha256, record.xml_attachment_id.raw, record.submission_state,
                                record.validation_ids.ids, record.invoice_number))
        self.assertGreater(len(record.history_ids), events, 'the history only grows')
        self.assertEqual(record.ui_status, 'superseded')
        self.assertFalse(record.needs_correction)
        # and it goes out like any document, under its own identity
        correction.action_prepare()
        correction.action_generate_xml()
        self._validated(correction)
        submission, _trap = self._submit(correction)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertIn(correction.uuid.encode(), correction.xml_attachment_id.raw)

    def test_clicking_twice_gives_one_correction(self):
        record = self._refused_by_asp()
        self.assertEqual(self._correct(record), self._correct(record))
        self.assertEqual(len(record.move_id.nc_einvoice_ids), 2)

    def test_a_negative_message_level_status_is_actionable(self):
        record, submission = self._queued()
        self._run(submission)
        self.assertFalse(record.needs_correction)
        self._mls(submission, 'RE')
        self.assertEqual((record.mls_state, record.submission_state), ('rejected', 'asp_accepted'))
        self.assertTrue(record.needs_correction)
        self.assertTrue(self._correct(record))

    def test_an_accepted_or_undecided_document_cannot_be_corrected(self):
        record, submission = self._queued()
        for step in (lambda: None, lambda: self._run(submission), lambda: self._mls(submission, 'AP')):
            step()
            with self.assertRaises(UserError):
                record.action_correct_and_resubmit()
            with self.assertRaises(UserError):
                record.move_id.button_draft()
            with self.assertRaises(UserError):
                record.move_id.button_cancel()

    def test_the_correction_needs_the_einvoicing_role(self):
        record = self._refused_by_asp()
        clerk = self._user('einv_no_role', ['account.group_account_invoice'])
        with self.assertRaises(AccessError):
            record.with_user(clerk).action_correct_and_resubmit()
        user = self._user('einv_corrector', ['ncollection_uae_einvoicing.group_einvoice_user',
                                             'account.group_account_invoice'])
        self.assertTrue(record.with_user(user).action_correct_and_resubmit()['res_id'])

    def test_the_accounting_document_is_corrected_then_resubmitted(self):
        record = self._refused_by_asp()
        sent_lines, payload = len(record.line_ids), record.payload_json
        move, number = record.move_id, record.move_id.name
        move.button_draft()
        with self.assertRaisesRegex(UserError, 'Post the corrected'):
            record.action_correct_and_resubmit()
        move.invoice_line_ids[0].write({'price_unit': 150.0})
        move.action_post()
        self.assertEqual(move.name, number)
        correction = self._correct(record)
        correction.action_prepare()
        correction.action_generate_xml()
        self.assertIn(b'>315.00<', correction.xml_attachment_id.raw)
        self.assertIn(b'>210.00<', record.xml_attachment_id.raw, 'what was sent stays what was sent')
        self.assertEqual((len(record.line_ids), record.payload_json), (sent_lines, payload))

    def test_deleting_a_line_of_the_refused_document_is_possible_and_keeps_the_evidence(self):
        record = self._refused_by_asp()
        move, xml = record.move_id, record.xml_attachment_id.raw
        move.button_draft()
        move.invoice_line_ids = [(5, 0, 0), (0, 0, {
            'product_id': self.product.id, 'quantity': 1, 'price_unit': 70.0, 'tax_ids': [(6, 0, self.tax_s.ids)]})]
        move.action_post()
        self.assertEqual(record.xml_attachment_id.raw, xml)
        correction = self._correct(record)
        correction.action_prepare()
        self.assertEqual(len(correction.line_ids), 1)

    def test_a_document_never_accepted_by_an_asp_may_be_cancelled_one_refused_later_may_not(self):
        self._refused_by_asp().move_id.button_cancel()
        record, submission = self._queued()
        self._run(submission)
        self._mls(submission, 'RE')
        with self.assertRaises(UserError):
            record.move_id.button_cancel()

    def test_a_dead_submission_can_be_restarted_or_corrected_not_both(self):
        record, submission = self._queued()
        self.adapter.submit = lambda request: contract.SubmissionResult(
            status='failed', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            error=contract.AdapterError(contract.ErrorCategory.PERMANENT, 'x', 'never stored'), not_stored=True)
        self.assertEqual(self._run(submission), 'dead')
        self.assertTrue(record.needs_correction)
        with trap_jobs():
            record.action_retry_submission()
        self.assertFalse(record.needs_correction)
        self.assertEqual(self._run(submission), 'dead')
        self._correct(record)
        with self.assertRaises(UserError):
            record.action_retry_submission()

    def test_a_refused_document_stays_overdue_until_it_is_corrected(self):
        record = self._refused_by_asp()
        self.env.cr.execute("UPDATE ncollection_einvoice SET issue_deadline = '2020-01-01' WHERE id = %s",
                            (record.id,))
        record.invalidate_recordset()
        Einvoice = self.env['ncollection.einvoice']
        self.assertTrue(record.is_overdue)
        self.assertIn(record, Einvoice.search([('is_overdue', '=', True)]))
        self._correct(record)
        record.invalidate_recordset()
        self.assertFalse(record.is_overdue)
        self.assertNotIn(record, Einvoice.search([('is_overdue', '=', True)]))
        self.assertIn(record, Einvoice.search([('is_overdue', '=', False)]))


@tagged('post_install', '-at_install')
class TestHonestStates(CorrectionCase):

    def _events(self, submission, *pairs):
        with trap_jobs():
            self.env['ncollection.einvoice.event']._nc_ingest(self.provider, [contract.CallbackEvent(
                kind=kind, status=status, correlation_id=submission.correlation_id,
                asp_document_id=submission.asp_document_id, occurred_at=None,
                message_id='%s-%s-%d' % (kind, status, i),
                metadata={'tdd_reference': 'sha:1'} if kind == 'fta' else {})
                for i, (kind, status) in enumerate(pairs)], 'poll')

    def test_a_tax_data_document_is_not_a_report_to_the_fta(self):
        record, submission = self._queued()
        self._run(submission)
        self._events(submission, ('fta', 'tdd_available'))
        self.assertEqual((record.fta_state, record.tdd_reference, record.fta_reference),
                         ('tdd_available', 'sha:1', False))
        self.assertNotEqual(record.fta_state, 'reported')
        self._events(submission, ('fta', 'reported'))
        self.assertEqual(record.fta_state, 'reported', 'only a provider that says so moves it')

    def test_a_failed_delivery_is_not_final_and_is_not_sent_again(self):
        record, submission = self._queued()
        self._run(submission)
        self._events(submission, ('exchange', 'retrying'))
        self.assertEqual((record.exchange_state, record.needs_correction), ('retrying', False))
        self.assertIn('nothing to do', self._run(submission))
        with self.assertRaises(UserError):
            record.action_submit()
        self._events(submission, ('exchange', 'delivered'), ('mls', 'AP'))
        self.assertEqual((record.exchange_state, record.mls_state, record.ui_status),
                         ('delivered', 'accepted', 'accepted'))

    def test_a_document_that_is_only_reported_is_not_called_delivered(self):
        record, submission = self._queued()
        self._run(submission)
        self._events(submission, ('exchange', 'report_only'), ('mls', 'not_applicable'))
        self.assertEqual((record.exchange_state, record.mls_state), ('report_only', 'not_applicable'))

    def test_a_trigger_is_never_stored_and_only_reads_again(self):
        record, submission = self._queued()
        self._run(submission)
        Event = self.env['ncollection.einvoice.event']
        before = Event.sudo().search_count([])

        def trigger(asp_id, message):
            return contract.CallbackEvent(kind='trigger', status='outbound', correlation_id=None,
                                          asp_document_id=asp_id, occurred_at=None, message_id=message)
        with trap_jobs() as trap:
            Event._nc_ingest(self.provider, [trigger(submission.asp_document_id, 'a'),
                                             trigger(submission.asp_document_id, 'b'),
                                             trigger('SOMEBODY-ELSES', 'c')], 'callback')
        trap.assert_jobs_count(1, only=submission._nc_job_poll)
        self.assertEqual(Event.sudo().search_count([]), before)
        self.assertEqual(record.exchange_state, 'pending')

    def test_polling_slows_down_and_stops(self):
        _record, submission = self._queued()
        self._run(submission)
        for age, expected in ((timedelta(hours=1), transport.POLL_INTERVAL), (timedelta(days=3), timedelta(hours=2)),
                              (timedelta(days=20), timedelta(hours=24)), (timedelta(days=90), None)):
            # measured from the acceptance, however long the document waited before it was sent
            self.env.cr.execute('UPDATE ncollection_einvoice_submission SET last_attempt_at = %s, create_date = %s '
                                'WHERE id = %s', (fields.Datetime.now() - age, fields.Datetime.now()
                                                  - timedelta(days=200), submission.id))
            submission.invalidate_recordset()
            submission._nc_job_poll()
            if expected is None:
                self.assertFalse(submission.next_poll_at)
            else:
                self.assertAlmostEqual((submission.next_poll_at - fields.Datetime.now()).total_seconds(),
                                       expected.total_seconds(), delta=expected.total_seconds() * 0.11)

    def test_an_invoice_changed_after_validation_is_not_submitted_with_the_old_xml(self):
        record = self._validated_einvoice()
        move = record.move_id
        move.button_draft()
        with self.assertRaises(UserError):
            record.action_submit()
        move.invoice_line_ids[0].write({'price_unit': 150.0})
        move.action_post()
        with self.assertRaisesRegex(UserError, 'changed since'):
            record.action_submit()
        self.assertEqual(record.submission_state, 'not_submitted')
        record.action_prepare()
        record.action_generate_xml()
        self._validated(record)
        self._submit(record)
        self.assertIn(b'>315.00<', record.xml_attachment_id.raw)

    def test_a_document_prepared_under_an_older_release_is_not_validated_or_sent(self):
        record = self._validated_einvoice()
        record.sudo().write({'spec_version': 'pint-ae-1.0.4'})
        with self.assertRaises(UserError):
            record.action_submit()
        self.assertEqual(record.submission_state, 'not_submitted')

    def test_a_submitted_document_keeps_the_release_it_was_issued_with(self):
        record, submission = self._queued()
        self.env.flush_all()
        self.env.cr.execute("UPDATE ncollection_einvoice SET spec_version = 'pint-ae-1.0.4' WHERE id = %s",
                            (record.id,))
        record.invalidate_recordset()
        self.assertEqual(record._nc_profile().key, 'pint-ae-1.0.4')
        self.assertNotEqual(spec.get_profile().key, 'pint-ae-1.0.4')
