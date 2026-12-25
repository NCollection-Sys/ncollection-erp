# -*- coding: utf-8 -*-
"""What the independent reviews of 2026-12-19 found in the transport and the corrections, each pinned by a test."""

from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.queue_job.tests.common import trap_jobs

from ..lib import adapter_contract as contract
from ..lib import inbound_parse
from .test_correction import CorrectionCase
from .test_inbound import BUYER_TIN, SELLER_TIN, InboundCase

USER = 'ncollection_uae_einvoicing.group_einvoice_user'
MANAGER = 'ncollection_uae_einvoicing.group_einvoice_manager'
FORGED = {
    'default_local_state': 'validated', 'default_submission_state': 'asp_accepted', 'default_mls_state': 'accepted',
    'default_locked': True, 'default_uuid': '00000000-0000-4000-8000-000000000000', 'default_payload_json': '{}',
    'default_xml_sha256': 'f' * 64, 'default_asp_reference': 'forged', 'default_state': 'done',
    'default_asp_document_id': 'forged', 'default_at': '2001-01-01 00:00:00', 'default_response_digest': 'forged',
    'default_from_state': 'forged', 'default_environment': 'forged',
}


@tagged('post_install', '-at_install')
class TestTransportHardening(CorrectionCase):

    def _dead(self):
        record, submission = self._queued()
        self.adapter.submit = lambda request: contract.SubmissionResult(
            status='failed', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            not_stored=True, error=contract.AdapterError(contract.ErrorCategory.PERMANENT, 'x', 'never stored'))
        self.assertEqual(self._run(submission), 'dead')
        del self.adapter.submit
        return record, submission

    # ------------------------------------------------------------ an open send survives every local failure
    def test_a_local_failure_never_closes_an_open_send(self):
        record, submission = self._queued()
        self.adapter.faults = ['lost']
        self._run(submission)
        self.assertEqual(self._open_intents(submission), 1)
        broken = contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'production-not-enabled', 'x')
        Model = type(self.env['ncollection.einvoice'])
        with self.assertLogs('odoo.addons.ncollection_uae_einvoicing.models.transport', 'ERROR'):
            for error in (broken, ValueError('an adapter that cannot be built')):
                submission.sudo().write({'state': 'retry_wait'})
                self._due(submission)
                with patch.object(Model, '_nc_adapter', side_effect=error):
                    self._run(submission)
                self.assertEqual(self._open_intents(submission), 1, 'nothing was learned about the earlier send')
                self.assertTrue(submission.outcome_unknown)
                self.assertFalse(record.needs_correction)
        submission.sudo().write({'state': 'retry_wait'})
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(self.adapter.calls, 1, 'recovered, not sent again')

    def test_a_failed_submission_of_unknown_outcome_is_not_a_refusal(self):
        """What an upgraded database, or a bug, could leave behind."""
        record, submission = self._dead()
        self.assertTrue(record.needs_correction)
        submission.sudo().write({'outcome_unknown': True})
        self.assertFalse(record.needs_correction)
        with self.assertRaises(UserError):
            record.move_id.button_draft()
        submission.sudo().write({'outcome_unknown': False})
        self.env['ncollection.einvoice.submission.send']._nc_open(submission, 2)
        with self.assertRaisesRegex(UserError, 'not known yet'):
            record.action_correct_and_resubmit()

    # ------------------------------------------------------------ a restart sends what the books say
    def test_a_failed_submission_restarts_only_for_the_same_accounting_document(self):
        record, submission = self._dead()
        manager = self._user('einv_restart', [MANAGER, 'account.group_account_invoice'])
        record.move_id.button_draft()
        with self.assertRaises(UserError):
            record.with_user(manager).action_retry_submission()
        record.move_id.invoice_line_ids[0].write({'price_unit': 150.0})
        record.move_id.action_post()
        with self.assertRaisesRegex(UserError, 'changed since'):
            record.with_user(manager).action_retry_submission()
        record.move_id.button_draft()
        record.move_id.invoice_line_ids[0].write({'price_unit': 100.0})
        record.move_id.action_post()
        with trap_jobs():
            record.with_user(manager).action_retry_submission()
        self.assertEqual(self._run(submission), 'accepted')

    def test_a_cancelled_invoice_is_never_sent_by_a_restart(self):
        record, _submission = self._dead()
        record.move_id.button_cancel()
        manager = self._user('einv_restart2', [MANAGER, 'account.group_account_invoice'])
        with self.assertRaises(UserError):
            record.with_user(manager).action_retry_submission()

    def test_writing_the_state_directly_is_no_way_around_the_lock(self):
        record, submission = self._queued()
        self._run(submission)
        accountant = self._user('einv_direct', ['account.group_account_manager'])
        move = record.move_id.with_user(accountant)
        for state in ('draft', 'cancel'):
            with self.assertRaises(UserError):
                move.write({'state': state})
        self.assertEqual(record.move_id.state, 'posted')

    # ------------------------------------------------------------ a client's context reaches no engine record
    def test_context_defaults_forge_neither_a_submission_nor_its_history(self):
        record = self._validated_einvoice()
        user = self._user('einv_forger', [USER, 'account.group_account_invoice'])
        with trap_jobs():
            record.with_user(user).with_context(**FORGED).action_submit()
        submission = record.sudo().current_submission_id
        self.assertEqual((submission.state, submission.asp_document_id), ('queued', False))
        self.assertNotEqual(submission.environment, 'forged')
        for line in record.sudo().history_ids:
            self.assertGreater(line.at.year, 2001)
            self.assertNotIn('forged', (line.from_state, line.response_digest))

    def test_context_defaults_forge_no_correction(self):
        record, submission = self._queued()
        self.adapter.fail_next = 'rejected'
        self._run(submission)
        user = self._user('einv_forger2', [USER, 'account.group_account_invoice'])
        action = record.with_user(user).with_context(**FORGED).action_correct_and_resubmit()
        correction = self.env['ncollection.einvoice'].browse(action['res_id'])
        self.assertEqual(
            (correction.local_state, correction.submission_state, correction.mls_state, correction.locked),
            ('draft', 'not_submitted', 'pending', False))
        self.assertFalse(correction.payload_json or correction.xml_sha256 or correction.asp_reference)
        self.assertNotEqual(correction.uuid, FORGED['default_uuid'])

    # ------------------------------------------------------------ one document, one provider environment
    def test_a_document_is_never_asked_of_another_environment(self):
        _record, submission = self._queued()
        self.adapter.faults = ['lost']
        self._run(submission)
        self._age_intents(submission)
        with self.assertRaises(UserError):
            submission.sudo().write({'environment': 'another:sandbox'})
        self.env.flush_all()
        self.env.cr.execute("UPDATE ncollection_einvoice_submission SET environment = 'another:sandbox' WHERE id = %s",
                            (submission.id,))
        submission.invalidate_recordset()
        self._due(submission)
        self.assertEqual(self._run(submission), 'attention')
        self.assertEqual(submission.error_code, 'environment-changed')
        self.assertEqual((self.adapter.calls, self._open_intents(submission)), (1, 1))

    def test_a_connection_in_use_never_becomes_another_provider(self):
        """Not even when nothing is outstanding: another provider is another connection (test_connection.py)."""
        _record, submission = self._queued()
        self.assertTrue(submission.environment)
        for _step in range(2):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self.provider.write({'adapter': False})
            self._run(submission)


@tagged('post_install', '-at_install')
class TestInboundHardening(InboundCase):

    def _document(self):
        return self._xml()

    def test_the_document_must_be_addressed_to_us_when_the_provider_names_nobody(self):
        """A document that only names us as its ISSUER is not a received one."""
        xml = self._xml()
        self.tenant.partner_id.write({'nc_tin': SELLER_TIN, 'nc_trn': False})
        self._refuse(xml)

    def _refuse(self, xml):
        with self.assertRaises(contract.AdapterError) as caught:
            self._receive(xml, 'IN-ISSUER', receiver=None)
        self.assertEqual(caught.exception.code, 'inbound-not-ours')

    def test_a_sender_that_is_not_the_issuer_goes_to_review_and_claims_nothing(self):
        xml = self._xml()
        self.adapter.receive('IN-S1', xml, receiver_endpoint='0235:' + BUYER_TIN, sender_endpoint='0235:1777777777')
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs():
            record = Inbound._nc_receive(self.provider, 'IN-S1')
            record._nc_process()
        self.assertEqual((record.state, record.reason_code), ('review', 'NCOLLECTION:inbound_sender'))
        self.assertFalse(record.domain_key)
        self.adapter.receive('IN-S2', xml, receiver_endpoint='0235:' + BUYER_TIN, sender_endpoint='0235:' + SELLER_TIN)
        with trap_jobs():
            real = Inbound._nc_receive(self.provider, 'IN-S2')
            real._nc_process()
        self.assertEqual(real.state, 'bill_created', 'the real document is not a duplicate of the false one')

    def test_numbers_and_dates_that_cannot_be_used_are_recorded_as_unreadable(self):
        xml = self._xml()
        payable = xml.split(b'<cbc:PayableAmount')[1].split(b'>')[1].split(b'<')[0]
        issued = str(fields.Date.today()).encode()
        for index, (old, new) in enumerate(((b'>' + payable + b'</cbc:PayableAmount', b'>NaN</cbc:PayableAmount'),
                                            (b'<cbc:IssueDate>' + issued, b'<cbc:IssueDate>soon'))):
            broken = xml.replace(old, new)
            self.assertNotEqual(broken, xml)
            with self.assertRaises(inbound_parse.InboundError):
                inbound_parse.parse(broken)
            record = self._receive(broken, 'IN-BAD-%d' % index, receiver='0235:' + BUYER_TIN)
            self.assertEqual(record.state, 'validation_failed')

    def test_the_inbound_position_is_the_engines(self):
        manager = self._user('einv_cursor', [MANAGER], company=self.tenant)
        with self.assertRaises(UserError):
            self.provider.with_user(manager).write({'nc_inbound_cursor': '9999'})
