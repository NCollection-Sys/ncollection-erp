# -*- coding: utf-8 -*-
"""The ENGINE with the DocFlow adapter over the scripted server: real records and real PINT-AE XML, a company that
changes from another provider to DocFlow and back. It proves the wiring, not the provider."""

import os
import uuid as uuidlib
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from odoo.addons.ncollection_uae_einvoicing.tests.test_transport import TransportCase
from odoo.addons.queue_job.tests.common import trap_jobs

from ..lib import docflow
from .scripted_docflow import COMPANY, ScriptedDocflow
from .test_docflow_adapter import OTHER, ubl


@tagged('post_install', '-at_install')
class TestDocflowEngine(TransportCase):

    def setUp(self):
        super().setUp()
        docflow._TOKENS.clear()
        self.addCleanup(docflow._TOKENS.clear)
        self.first = self.provider
        self.server = ScriptedDocflow(self.company.partner_id.nc_trn)
        self.docflow = self.env['ncollection.einvoice.provider'].sudo().create({
            'name': 'DocFlow', 'company_id': self.company.id, 'adapter': 'docflow', 'nc_docflow_company': COMPANY})
        first = self.adapter

        def adapter(_records, provider):
            if provider == self.first:
                return first
            return docflow.DocflowAdapter(
                provider, lambda name: {'password': 'right-password'}.get(name, 'user@example.com'),
                transport=self.server)
        patcher = patch.object(type(self.env['ncollection.einvoice']), '_nc_adapter', adapter)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _use(self, new, old):
        with trap_jobs():
            new._nc_job_check()
        self.assertEqual(new.state, 'verified', new.nc_check_error)
        if new.nc_link_state == 'staged':
            new.action_nc_approve()
        old.sudo().action_nc_drain()
        new.action_nc_activate()

    def _sent(self):
        submission, _trap = self._submit(self._validated_einvoice())
        self.env.flush_all()
        submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1)})
        with trap_jobs():
            return submission, submission._nc_job_submit()

    def test_a_company_changes_to_docflow_and_its_old_documents_stay_where_they_are(self):
        old, result = self._sent()
        self.assertEqual(result, 'accepted')
        before = (old.provider_id, old.asp_document_id, old.route_generation, old.einvoice_id.xml_attachment_id.raw)
        self._use(self.docflow, self.first)
        new, result = self._sent()
        self.assertEqual((result, new.provider_id, new.route_generation), ('accepted', self.docflow, 2))
        self.assertEqual(self.server.posted, [new.einvoice_id.xml_attachment_id.raw], 'the exact archived bytes')
        with trap_jobs():
            self.assertEqual(old._nc_job_poll(), 'polled')
            self.assertEqual(new._nc_job_poll(), 'polled')
        self.assertEqual(before, (old.provider_id, old.asp_document_id, old.route_generation,
                                  old.einvoice_id.xml_attachment_id.raw))
        self.assertFalse(any(old.asp_document_id in path for _method, path in self.server.calls))
        self.assertEqual((new.provider_status, new.awaiting_send), ('Issued', True))
        self.assertEqual(new.einvoice_id.fta_state, 'pending')
        self.assertFalse(new.einvoice_id.fta_evidence, 'the reader is told that DocFlow gives no FTA answer')

    def test_a_lost_answer_is_found_and_never_sent_twice(self):
        self._use(self.docflow, self.first)
        self.server.after_store = 'lose'
        submission, result = self._sent()
        self.assertEqual((result, submission.outcome_unknown), ('retry', True))
        submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1)})
        with trap_jobs():
            self.assertEqual(submission._nc_job_submit(), 'accepted')
        self.assertEqual(len(self.server.posted), 1)

    def test_an_answer_lost_for_good_waits_for_a_person(self):
        self._use(self.docflow, self.first)
        self.server.after_store, self.server.listed = 'lose', False
        submission, _result = self._sent()
        for _again in range(8):
            submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1),
                                     'last_attempt_at': fields.Datetime.now() - timedelta(hours=2),
                                     'absence_checked_at': fields.Datetime.now() - timedelta(hours=1)})
            with trap_jobs():
                submission._nc_job_submit()
        self.assertEqual((len(self.server.posted), submission.outcome_unknown), (1, True))
        self.assertNotEqual(submission.state, 'done')
        self.docflow.sudo().action_nc_drain()
        with self.assertRaises(UserError):
            self.first.action_nc_activate()  # no other provider while nobody knows what became of it

    def test_a_refusal_after_sending_calls_a_person_and_changes_no_state(self):
        self._use(self.docflow, self.first)
        submission, _result = self._sent()
        einvoice = submission.einvoice_id
        states = (einvoice.submission_state, einvoice.exchange_state, einvoice.fta_state, einvoice.mls_state)
        self.server.documents[submission.asp_document_id]['status'] = 6
        with trap_jobs():
            submission._nc_job_poll()
        self.assertEqual(submission.review_code, 'DocFlow: Rejected')
        self.assertEqual(states, (einvoice.submission_state, einvoice.exchange_state, einvoice.fta_state,
                                  einvoice.mls_state))

    def _statement(self, *names):
        return self.env['ir.attachment'].with_user(self.operator).create(
            [{'name': name, 'raw': name.encode()} for name in names])

    def test_an_ended_document_is_settled_by_the_written_word_only(self):
        self._use(self.docflow, self.first)
        submission, _result = self._sent()
        einvoice = submission.einvoice_id
        self.operator = self._user('docflow_operator', ['ncollection_uae_einvoicing.group_einvoice_operator'])
        decided = submission.with_user(self.operator)
        self.server.documents[submission.asp_document_id]['status'] = 6
        with trap_jobs():
            submission._nc_job_poll()
        self.assertTrue(submission.provider_ended)
        with self.assertRaisesRegex(UserError, 'written statement'):
            einvoice.sudo().action_provider_reviewed()
        with self.assertRaises(UserError):
            decided._nc_settle('absent', None, 'letter', self._statement('a.pdf'))
        self.assertFalse(einvoice.needs_correction)
        decided._nc_settle('refused', None, 'letter 7', self._statement('letter.pdf', 'annex.pdf'))
        self.assertEqual((einvoice.exchange_state, einvoice.needs_correction, submission.review_code),
                         ('rejected_by_buyer_asp', True, False))
        kept = einvoice.history_ids.filtered(lambda row: row.event == 'settled_by_evidence').attachment_id
        self.assertEqual(sorted(kept.mapped('name')), ['annex.pdf', 'letter.pdf'], 'every file is kept')

    def test_a_number_docflow_knows_from_elsewhere_is_never_freed_by_itself(self):
        self._use(self.docflow, self.first)
        record = self._validated_einvoice()
        self.server.store(ubl(record.invoice_number, str(uuidlib.uuid4())))
        submission, _trap = self._submit(record)
        submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1)})
        with trap_jobs():
            self.assertEqual(submission._nc_job_submit(), 'attention')
        self.assertEqual((submission.error_code, submission.outcome_unknown), ('number-in-use', True))
        self.assertTrue(record.locked)
        self.assertFalse(record._nc_is_refused())
        self.assertFalse(submission._nc_withdraw())
        self.assertFalse(self.server.posted)

    def test_monitoring_and_the_change_say_that_nothing_is_received(self):
        find = self.env['ncollection.einvoice.alert']._nc_findings
        self.assertNotIn('inbound_none', find(self.company))
        wizard = self.env['ncollection.einvoice.switch.wizard'].create({'candidate_id': self.docflow.id})
        self.assertTrue(wizard.ends_reception)
        self._use(self.docflow, self.first)
        self.assertNotIn('inbound_none', find(self.company), 'the replaced connection is still read')
        self.first.action_nc_archive_connection()
        self.assertEqual(find(self.company)['inbound_none'], 1)

    def test_the_company_id_is_checked_and_fixed_by_the_first_use(self):
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.docflow.nc_docflow_company = 'not a guid'
        self.docflow.invalidate_recordset()
        self.docflow.state = 'verified'
        self.docflow.nc_docflow_company = OTHER
        self.assertEqual(self.docflow.state, 'configured', 'checked anew')
        self.docflow.nc_docflow_company = COMPANY
        self._use(self.docflow, self.first)
        for vals in ({'nc_docflow_company': OTHER}, {'nc_docflow_environment': 'production'}):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self.docflow.write(vals)
            self.docflow.invalidate_recordset()

    def test_a_company_that_is_someone_elses_is_never_verified(self):
        self.server.company['trn'] = '177777777100003'
        with trap_jobs():
            self.docflow._nc_job_check()
        self.assertNotEqual(self.docflow.state, 'verified')
        with self.assertRaises(UserError):
            self.docflow.action_nc_approve()

    def test_production_is_not_released(self):
        live = self.env['ncollection.einvoice.provider'].sudo().create({
            'name': 'Live', 'company_id': self.company.id, 'adapter': 'docflow',
            'nc_docflow_company': str(uuidlib.uuid4()), 'nc_docflow_environment': 'production'})
        with patch.dict(os.environ, {docflow.PRODUCTION_ENV: '1'}):
            self.assertIn('not released', ' '.join(live._nc_live_problems()))
