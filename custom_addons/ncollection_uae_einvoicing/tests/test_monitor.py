# -*- coding: utf-8 -*-
"""Alerts: every condition is seen, told once, resolved by itself, kept inside its company, and says nothing about a
document or a party."""

from datetime import timedelta
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.queue_job.job import Job

from ..lib import adapter_contract as contract
from ..models import monitor
from .test_operations import MANAGER, Category, OperationCase

USER = 'ncollection_uae_einvoicing.group_einvoice_user'
HOUR = timedelta(hours=1)


@tagged('post_install', '-at_install')
class TestMonitor(OperationCase):

    def setUp(self):
        super().setUp()
        self.Alert = self.env['ncollection.einvoice.alert']
        now = fields.Datetime.now()
        # a workspace where nothing is wrong
        self.provider.write({'nc_inbound_polled_at': now})
        self.crons = self.env['ir.cron']
        for name in monitor.CRONS:
            self.crons |= self.env.ref('ncollection_uae_einvoicing.' + name)
        self._sql('ir_cron', self.crons, lastcall=now)
        unmapped = patch.object(type(self.config), '_compute_unmapped_sale_tax_ids',
                                lambda configs: configs.update({'unmapped_sale_tax_ids': False}))
        unmapped.start()
        self.addCleanup(unmapped.stop)

    def _sql(self, table, records, **vals):
        """A state the engine reaches over days, set at once."""
        self.env.flush_all()
        self.env.cr.execute('UPDATE %s SET %s WHERE id IN %%s' % (table, ', '.join('%s = %%s' % k for k in vals)),
                            (*vals.values(), tuple(records.ids)))
        self.env.invalidate_all()

    def _check(self):
        self.Alert._nc_check(self.company)
        return {alert.kind: alert for alert in self.Alert.search(
            [('company_id', '=', self.company.id), ('state', '!=', 'resolved')])}

    def _job(self, method='_nc_job_poll', state='pending', age=2 * HOUR, company=None):
        job = Job(getattr(self.env['ncollection.einvoice.inbound'].with_company(company or self.company), method),
                  args=(self.provider.id, 'X')[:2 if method == '_nc_job_fetch' else 1], channel='root.einvoice')
        job.store()
        record = self.env['queue.job'].search([('uuid', '=', job.uuid)])
        self._sql('queue_job', record, state=state, date_created=fields.Datetime.now() - age)
        return record

    def _inbound(self, state, age=timedelta(0), number='1'):
        record = self.env['ncollection.einvoice.inbound'].sudo().create({
            'provider_id': self.provider.id, 'company_id': self.company.id, 'message_id': 'm' + number,
            'asp_document_id': 'd' + number})
        self._sql('ncollection_einvoice_inbound', record, state=state, create_date=fields.Datetime.now() - age)
        return record

    def test_nothing_wrong_nothing_said(self):
        self.assertEqual(self._check(), {})

    def test_every_condition_of_a_sent_document_is_seen_and_ends(self):
        record, submission = self._accepted()
        now, day = fields.Datetime.now(), timedelta(days=1)
        good_doc = {'submission_state': 'asp_accepted', 'mls_state': 'pending', 'fta_state': 'pending',
                    'exchange_state': 'delivered', 'issue_deadline': now + 30 * day}
        good_sub = {'state': 'done', 'poll_failures': 0, 'next_poll_at': now + HOUR, 'next_attempt_at': None,
                    'lease_until': None, 'last_attempt_at': now, 'attempt_count': 1}
        cases = [
            ('submission_failed', {'submission_state': 'permanent_failure'}, {'state': 'dead'}),
            ('submission_attention', {'submission_state': 'transient_failure'}, {'state': 'attention'}),
            ('rejected', {'submission_state': 'asp_rejected'}, {'state': 'rejected'}),
            ('rejected', {'mls_state': 'rejected'}, {}),
            ('rejected', {'exchange_state': 'rejected_by_buyer_asp'}, {}),
            ('fta_failed', {'fta_state': 'report_failed'}, {}),
            ('overdue', {'submission_state': 'not_submitted', 'issue_deadline': now - 2 * day}, {}),
            ('deadline_near', {'submission_state': 'not_submitted', 'issue_deadline': now + 3 * day}, {}),
            ('stuck', {}, {'state': 'queued', 'next_attempt_at': now - 2 * HOUR}),
            ('stuck', {}, {'state': 'in_flight', 'lease_until': now - 2 * HOUR}),
            ('stuck', {}, {'next_poll_at': now - 2 * HOUR}),
            ('stuck', {'exchange_state': 'retrying'}, {'last_attempt_at': now - 2 * day}),
            ('repeated_retries', {}, {'state': 'retry_wait', 'attempt_count': 5, 'next_attempt_at': now + HOUR}),
            ('polling_failed', {}, {'poll_failures': 3}),
        ]
        for kind, doc, sub in cases:
            with self.subTest(kind=kind, doc=doc, sub=sub):
                self._sql('ncollection_einvoice', record, **dict(good_doc, **doc))
                self._sql('ncollection_einvoice_submission', submission, **dict(good_sub, **sub))
                alerts = self._check()
                self.assertIn(kind, alerts)
                alert = alerts[kind]
                self.assertEqual((alert.record_count, alert.severity), (1, monitor.SEVERITY[kind]))
                action = alert.action_open_records()
                self.assertEqual(self.env[action['res_model']].search(action['domain']), record)
                self._sql('ncollection_einvoice', record, **good_doc)
                self._sql('ncollection_einvoice_submission', submission, **good_sub)
                self.assertEqual(self._check(), {})
                self.assertEqual(alert.state, 'resolved')
                self.assertTrue(alert.resolved_at)

    def test_what_needs_nothing_any_more_is_not_reported(self):
        record, submission = self._accepted()
        old = fields.Datetime.now() - timedelta(days=3)
        self._sql('ncollection_einvoice_submission', submission, last_attempt_at=old, next_poll_at=None, state='done')
        self._sql('ncollection_einvoice', record, exchange_state='pending', fta_state='reported')
        self.assertEqual(set(self._check()), {'stuck'})
        # refused by the buyer: that is one alert, not two, and none once it is corrected
        self._sql('ncollection_einvoice', record, mls_state='rejected')
        self.assertEqual(set(self._check()), {'rejected'})
        self._sql('ncollection_einvoice', record, superseded_by_id=self._validated_einvoice().id)
        self.assertNotIn('stuck', self._check())

    def _sent(self, record, submission, hours, fta='pending', mls='accepted', next_poll=HOUR):
        now = fields.Datetime.now()
        self._sql('ncollection_einvoice_submission', submission, last_attempt_at=now - hours * HOUR,
                  next_poll_at=next_poll and now + next_poll)
        self._sql('ncollection_einvoice', record, fta_state=fta, exchange_state='delivered', mls_state=mls)

    def test_an_answer_that_never_came_is_reported_and_becomes_history(self):
        record, submission = self._accepted()
        for hours, state, kinds in (
                (23, 'pending', set()), (23, 'tdd_available', set()),
                (25, 'pending', {'fta_late'}), (25, 'tdd_available', {'fta_late'}),
                (73, 'tdd_available', {'fta_overdue'}), (50 * 24, 'tdd_available', {'fta_overdue'}),
                (95 * 24, 'pending', set())):
            for next_poll in (HOUR, None):  # also when the provider says there is nothing more to read
                self._sent(record, submission, hours, state, next_poll=next_poll)
                self.assertEqual(set(self._check()), kinds, (hours, state, next_poll))
        # the receiving side's answer is another matter, and is still reported as before
        self._sent(record, submission, 50 * 24, 'reported', 'pending')
        self.assertEqual(set(self._check()), {'stuck'})

    def test_a_late_fta_answer_escalates_once_and_ends_with_the_answer(self):
        record, submission = self._accepted()
        self.config.write({'fta_warn_hours': 5, 'fta_late_hours': 10, 'alert_user_id': self.env.uid})
        self._sent(record, submission, 4)
        self.assertEqual(self._check(), {})
        self.assertEqual(record.fta_wait_level, 'waiting')
        self._sent(record, submission, 6)
        late = self._check()['fta_late']
        self.assertEqual((late.severity, late.record_count, record.fta_wait_level), ('warning', 1, 'late'))
        self.assertEqual(self._check()['fta_late'], late, 'one alert, however often it is checked')
        self._sent(record, submission, 11, 'tdd_available')
        alerts = self._check()
        self.assertEqual((set(alerts), late.state, record.fta_wait_level), ({'fta_overdue'}, 'resolved', 'overdue'))
        self.assertEqual(alerts['fta_overdue'].severity, 'critical')
        action = alerts['fta_overdue'].action_open_records()
        self.assertEqual(self.env[action['res_model']].search(action['domain']), record)
        # refused by the buyer's side: the authority's answer is owed all the same
        self._sent(record, submission, 11, 'tdd_available', 'rejected')
        self.assertIn('fta_overdue', self._check())
        self._sent(record, submission, 11, 'tdd_available')
        # nothing was concluded and nothing was sent again
        self.assertEqual((record.fta_state, record.submission_state), ('tdd_available', 'asp_accepted'))
        self.assertEqual((submission.state, len(record.submission_ids)), ('done', 1))
        # the answer arrives by an ordinary status read: the alert ends by itself
        event = contract.CallbackEvent(kind='fta', status='reported', message_id='late-answer',
                                       correlation_id=submission.correlation_id, occurred_at=None,
                                       asp_document_id=submission.asp_document_id)
        self.env['ncollection.einvoice.event']._nc_ingest(self.provider, [event], 'poll')
        self.assertEqual((record.fta_state, record.fta_wait_level, record.fta_waiting_since),
                         ('reported', False, False))
        self.assertEqual((self._check(), alerts['fta_overdue'].state), ({}, 'resolved'))

    def test_the_fta_limits_are_the_companys_and_sane(self):
        for warn, late in ((0, 5), (10, 5), (24, 2000)):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.config.write({'fta_warn_hours': warn, 'fta_late_hours': late})

    def test_a_status_read_that_failed_is_not_a_synchronisation(self):
        record, submission = self._accepted()
        with patch.object(type(self.env['ncollection.einvoice']), '_nc_adapter',
                          side_effect=contract.AdapterError(Category.TRANSIENT, 'down', 'down')):
            submission._nc_job_poll()
        self.assertTrue(submission.last_polled_at)
        self.assertFalse(submission.last_synced_at)
        submission._nc_job_poll()
        self.assertTrue(submission.last_synced_at)
        self.assertEqual(self.env['ncollection.einvoice.monitor'].create(
            {'company_id': self.company.id}).status_synced_at, submission.last_synced_at)

    def test_the_mode_says_what_the_engine_does(self):
        record = self._validated_einvoice()
        move, provider = record.move_id, self.provider

        def modes():
            self.env.invalidate_all()
            return {self.config.mode, provider.nc_mode, record.mode, move.nc_einvoice_mode,
                    self.env['ncollection.einvoice.monitor'].create({'company_id': self.company.id}).mode}
        environment = type(provider)
        with patch.object(environment, '_nc_environment', lambda self: 'x:sandbox'):
            self.assertEqual(modes(), {'sandbox'})
            self.config.enabled = False
            self.assertEqual(modes(), {'disabled'})
            self.assertFalse(provider._nc_ready())
            self.config.enabled = True
        with patch.object(environment, '_nc_environment', lambda self: 'x:production'):
            self.assertEqual(modes(), {'unconfirmed'})
            self.assertFalse(provider._nc_ready())
            provider.sudo().nc_live_key = '|'.join(provider._nc_live_identity())
            self.assertEqual(modes(), {'production'})

    def test_a_cancelled_invoice_is_nobodys_deadline(self):
        record = self._validated_einvoice()
        self._sql('ncollection_einvoice', record, issue_deadline=fields.Date.today() - timedelta(days=5))
        self.assertEqual(set(self._check()), {'overdue'})
        self._sql('account_move', record.move_id, state='cancel')
        self.assertEqual(self._check(), {})
        self.assertFalse(record.is_overdue)

    def test_a_company_that_stopped_is_still_resolved(self):
        record = self._inbound('review')
        self._check()
        self.config.enabled = False
        self._sql('ncollection_einvoice_provider', self.provider, adapter=None, nc_link_state='archived')
        self._sql('ncollection_einvoice_inbound', record, state='rejected')
        self.Alert._nc_cron_check()
        self.assertFalse(self.Alert.search([('company_id', '=', self.company.id), ('state', '!=', 'resolved')]))

    def test_the_figures_of_another_company_are_not_computed(self):
        other = self._company('Figures Co', tin='1333333333')
        self.env['ncollection.einvoice.provider'].create({'name': 'Hidden ASP', 'company_id': other.id})
        self._sql('ncollection_einvoice_provider', self.env['ncollection.einvoice.provider'].search(
            [('company_id', '=', other.id)]), adapter='nc_test_fake')
        user = self._user_with('figures-user', USER)
        shown = self.env['ncollection.einvoice.monitor'].with_user(user).new({'company_id': other.id})
        self.assertFalse(shown.provider_name)

    def test_received_documents(self):
        for number, (kind, state, age) in enumerate([
                ('inbound_review', 'review', HOUR), ('inbound_review', 'unmatched', HOUR),
                ('inbound_review', 'validation_failed', HOUR), ('inbound_review', 'validating', 2 * HOUR),
                ('duplicates', 'duplicate', HOUR)]):
            with self.subTest(state=state):
                record = self._inbound(state, age, str(number))
                self.assertEqual(set(self._check()), {kind})
                self._sql('ncollection_einvoice_inbound', record, state='rejected')
                self.assertEqual(self._check(), {})
        self._inbound('duplicate', timedelta(days=9), 'old')
        self._inbound('validating', timedelta(0), 'new')
        self.assertEqual(self._check(), {})

    def test_background_jobs(self):
        failed = self._job(state='failed')
        self.assertEqual(set(self._check()), {'jobs_failed'})
        self._sql('queue_job', failed, date_created=fields.Datetime.now() - timedelta(days=2))
        self.assertEqual(self._check(), {}, 'it was queued again since')
        self._sql('queue_job', failed, state='done')
        waiting = self._job()
        self.assertEqual(set(self._check()), {'backlog'})
        later = fields.Datetime.now() + HOUR
        self._sql('queue_job', waiting, eta=later)
        self.assertEqual(self._check(), {}, 'a job that is meant to wait is not late')
        self._sql('queue_job', waiting, state='done')
        self._job('_nc_job_fetch', 'failed')
        self.assertEqual(set(self._check()), {'jobs_failed', 'inbound_missing'})

    def test_a_schedule_that_stopped_and_a_check_that_is_missing(self):
        self._sql('ir_cron', self.crons[:1], lastcall=fields.Datetime.now() - HOUR)
        self.assertEqual(self._check()['jobs_stale'].record_count, 1)
        self._sql('ir_cron', self.crons, lastcall=fields.Datetime.now())
        self.provider.write({'nc_inbound_polled_at': fields.Datetime.now() - 2 * HOUR})
        self.assertEqual(set(self._check()), {'sync_overdue'})
        self.provider.nc_poll_inbound_minutes = 60
        self.assertEqual(self._check(), {}, 'a company that checks every hour is not late after two')

    def test_the_access_to_the_provider(self):
        Health = self.env['ncollection.einvoice.health']
        for kind, error in (
                ('authentication', contract.AdapterError(Category.AUTHENTICATION, '401', 'x', 401)),
                ('configuration', contract.AdapterError(Category.CONFIGURATION, 'legal-entity-not-assigned', 'x')),
                ('rate_limited', contract.AdapterError(Category.TRANSIENT, '429', 'x', 429))):
            Health._nc_note(self.provider, error)
            self.assertEqual(set(self._check()), {kind})
            Health._nc_note(self.provider)
            self.assertEqual(self._check(), {}, 'the provider answered: resolved')
        Health._nc_note(self.provider, contract.AdapterError(Category.TRANSIENT, 'ReadTimeout', 'x'))
        self.assertEqual(self._check(), {}, 'one timeout is nobody\'s business')
        Health._nc_of(self.provider).write({'failing_since': fields.Datetime.now() - HOUR})
        self.assertEqual(set(self._check()), {'connectivity'})

    def test_told_once_updated_and_told_again_when_it_comes_back(self):
        responsible = self._user_with('responsible', USER)
        self.config.alert_user_id = responsible
        record = self._inbound('review')
        with self.mock_mail_off():
            alert = self._check()['inbound_review']
        self.assertEqual(alert.activity_ids.user_id, responsible)
        self._inbound('review', number='2')
        self.assertEqual(self._check()['inbound_review'], alert)
        self.assertEqual((alert.record_count, len(alert.activity_ids)), (2, 1))
        alert.with_user(responsible).action_acknowledge()
        self.assertEqual((alert.state, alert.acknowledged_by), ('acknowledged', responsible))
        self.assertEqual(self._check()['inbound_review'].state, 'acknowledged', 'a check does not undo it')
        everything = self.env['ncollection.einvoice.inbound'].search([('company_id', '=', self.company.id)])
        self._sql('ncollection_einvoice_inbound', everything, state='rejected')
        self.assertEqual(self._check(), {})
        self.assertFalse(alert.activity_ids)
        self._sql('ncollection_einvoice_inbound', record, state='review')
        again = self._check()['inbound_review']
        self.assertNotEqual(again, alert)
        self.assertEqual(again.state, 'open')

    def mock_mail_off(self):
        def never(*_args, **_kwargs):
            raise AssertionError('an alert sent an e-mail')
        return patch.object(type(self.env['mail.mail']), 'create', never)

    @mute_logger('odoo.sql_db')
    def test_one_alert_per_problem_in_the_database(self):
        self._inbound('review')
        self._check()
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            self.Alert.sudo().create({'company_id': self.company.id, 'kind': 'inbound_review', 'severity': 'warning'})

    def test_an_alert_stays_in_its_company_and_names_nobody(self):
        other = self._company('Another Seller', tin='1555555555')
        self._inbound('review')
        self._job(state='failed', company=other)
        self.assertEqual(set(self._check()), {'inbound_review'}, 'the other company\'s job is not ours')
        self.env['ncollection.einvoice.config'].create({'company_id': other.id, 'enabled': True})
        self.Alert._nc_check(other)
        stranger = self.env['res.users'].create({
            'name': 'other-accountant', 'login': 'other-accountant', 'company_id': other.id,
            'company_ids': [(6, 0, other.ids)], 'group_ids': [(6, 0, [self.env.ref(USER).id])]})
        theirs = self.Alert.with_user(stranger).with_context(allowed_company_ids=other.ids)
        seen = theirs.search([])
        self.assertEqual((seen.company_id, set(seen.mapped('kind'))), (other, {'jobs_failed'}))
        mine = theirs.browse(self.Alert.search([('company_id', '=', self.company.id)]).ids)
        with self.assertRaises(AccessError):
            mine.read(['kind'])
        with self.assertRaises(AccessError):
            mine.action_open_records()
        self.assertNotIn(self.buyer.name, str(self.Alert.search([]).read()))

    def test_alerts_are_the_monitors_to_write(self):
        manager = self._user_with('alert-manager', MANAGER)
        self._inbound('review')
        alert = self._check()['inbound_review'].with_user(manager)
        with self.assertRaises(UserError):
            alert.write({'state': 'resolved'})
        with self.assertRaises(UserError):
            self.Alert.with_user(manager).create({'company_id': self.company.id, 'kind': 'stuck',
                                                  'severity': 'warning'})

    def test_the_dashboard_checks_when_opened_and_says_when_the_schedule_stopped(self):
        user = self._user_with('dashboard-user', USER)
        self._inbound('review')
        Monitor = self.env['ncollection.einvoice.monitor'].with_user(user)
        action = Monitor.action_open()
        shown = Monitor.browse(action['res_id'])
        self.assertEqual((shown.warning_count, shown.alert_ids.kind), (1, 'inbound_review'))
        self.assertEqual(shown.received_count, 1)
        self.env['ir.config_parameter'].sudo().set_param(
            'ncollection_uae_einvoicing.monitor_ran_at', fields.Datetime.to_string(fields.Datetime.now() - HOUR))
        self.env.invalidate_all()
        self.assertTrue(shown.monitor_late)
        self.Alert._nc_cron_check()
        self.env.invalidate_all()
        self.assertFalse(shown.monitor_late)
        with self.assertRaises(UserError):
            Monitor.with_user(self._user_with('nobody')).action_open()

    def test_one_broken_company_does_not_blind_the_monitor(self):
        genuine = type(self.Alert)._nc_findings

        def broken(alerts, company):
            if company != self.company:
                raise ValueError('broken data')
            return genuine(alerts, company)
        other = self._company('Broken Co', tin='1444444444')
        self.env['ncollection.einvoice.config'].create({'company_id': other.id, 'enabled': True})
        self._inbound('review')
        with patch.object(type(self.Alert), '_nc_findings', broken), mute_logger(
                'odoo.addons.ncollection_uae_einvoicing.models.monitor'):
            self.Alert._nc_cron_check()
        self.assertTrue(self.Alert.search([('company_id', '=', self.company.id), ('kind', '=', 'inbound_review')]))

    def test_the_platform_reads_numbers_only(self):
        self._inbound('review')
        channel = self.env['res.users'].create({
            'name': 'sync', 'login': 'sync-test', 'group_ids': [
                (6, 0, [self.env.ref('ncollection_core.group_config_sync').id, self.env.ref('base.group_user').id])]})
        Service = self.env['ncollection.admin.service'].with_user(channel)
        answer = Service.einvoice_health({'actor': {'ref': 'u7', 'name': 'Platform'}})
        row = next(row for row in answer['alerts'] if row['kind'] == 'inbound_review')
        self.assertEqual(set(row), {'kind', 'severity', 'count', 'companies', 'since'})
        self.assertEqual(set(answer), {
            'alerts', 'failed_checks', 'providers', 'live', 'webhooks', 'oldest_sync', 'monitor_ran_at'})
        self.assertEqual(answer['failed_checks'], 0)
        for secret in (self.company.name, self.provider.name, self.buyer.name, '1987654321'):
            self.assertNotIn(secret, str(answer))
        with self.assertRaises(AccessError):
            self.env['ncollection.admin.service'].with_user(self._user_with('curious', MANAGER)).einvoice_health(
                {'actor': {'ref': 'u7', 'name': 'x'}})
        with self.assertRaises(UserError):
            Service.einvoice_health({'actor': {'ref': 'u7', 'name': 'x'}, 'company_id': 1})

    def test_every_problem_says_what_to_do(self):
        for kind, _severity, _label in monitor.KINDS:
            alert = self.Alert.new({'kind': kind, 'company_id': self.company.id})
            self.assertTrue(alert.advice, kind)
