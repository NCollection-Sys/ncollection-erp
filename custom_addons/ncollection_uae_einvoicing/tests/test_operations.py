# -*- coding: utf-8 -*-
"""How a provider is operated: polling as the default, the hold after a refused access, webhooks and production as
explicit decisions of a named administrator."""

from datetime import timedelta
from unittest.mock import patch

from psycopg2 import IntegrityError

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.queue_job.exception import RetryableJobError
from odoo.addons.queue_job.tests.common import trap_jobs

from ..lib import adapter_contract as contract
from ..lib import backoff
from .test_transport import TransportCase

OPERATOR = 'ncollection_uae_einvoicing.group_einvoice_operator'
MANAGER = 'ncollection_uae_einvoicing.group_einvoice_manager'
Category = contract.ErrorCategory


def refusing(category, code='x', http_status=None, retry_after=None):
    def call(*_args, **_kwargs):
        raise contract.AdapterError(category, code, 'refused', http_status, retry_after)
    return call


class OperationCase(TransportCase):

    def _accepted(self):
        record = self._validated_einvoice()
        submission, _trap = self._submit(record)
        self.assertEqual(self._run(submission), 'accepted')
        submission.next_poll_at = fields.Datetime.now() - timedelta(minutes=1)
        return record, submission

    def _user_with(self, login, *groups):
        return self.env['res.users'].create({
            'name': login, 'login': login, 'company_id': self.company.id, 'company_ids': [(6, 0, self.company.ids)],
            'group_ids': [(6, 0, [self.env.ref(group).id for group in ('base.group_user', *groups)])]})

    def _mine(self, trap, method):
        """The database may hold other companies' providers: only this one's jobs count."""
        return sum(job.method_name == method and job.args[:1] == (self.provider.id,) for job in trap.enqueued_jobs)

    def _health(self):
        self.provider.invalidate_recordset()
        return self.env['ncollection.einvoice.health']._nc_of(self.provider)


@tagged('post_install', '-at_install')
class TestPollingFirst(OperationCase):

    def test_a_new_provider_polls_and_listens_to_no_webhook(self):
        provider = self.env['ncollection.einvoice.provider'].new({'company_id': self.company.id})
        self.assertFalse(provider.nc_webhook_enabled)
        self.assertEqual((provider.nc_poll_status_minutes, provider.nc_poll_inbound_minutes), (15, 15))
        for cron in ('cron_einvoice_transport', 'cron_einvoice_inbound', 'cron_einvoice_monitor'):
            self.assertTrue(self.env.ref('ncollection_uae_einvoicing.' + cron).active)
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs() as trap:
            Inbound._nc_cron_enqueue()
            self.assertEqual(self._mine(trap, '_nc_job_poll'), 1)

    def test_the_intervals_are_the_companys_and_bounded(self):
        _record, submission = self._accepted()
        self.provider.nc_poll_status_minutes = 60
        submission._nc_job_poll()
        wait = (submission.next_poll_at - fields.Datetime.now()).total_seconds()
        self.assertAlmostEqual(wait, 3600, delta=370)
        self.provider.nc_poll_inbound_minutes = 45
        self.env['ncollection.einvoice.inbound']._nc_job_poll(self.provider.id)
        wait = (self.provider.nc_inbound_next_at - fields.Datetime.now()).total_seconds()
        self.assertAlmostEqual(wait, 2700, delta=280)
        for field, value in (('nc_poll_status_minutes', 1), ('nc_poll_inbound_minutes', 0),
                             ('nc_calls_per_minute', -1)):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.provider[field] = value

    def test_a_request_limit_shrinks_what_one_run_queues(self):
        self.assertEqual(self.provider._nc_poll_batch(), 200)
        self.provider.nc_calls_per_minute = 12
        self.assertEqual(self.provider._nc_poll_batch(), 15)
        self.provider.nc_calls_per_minute = 1
        self.assertEqual(self.provider._nc_poll_batch(), 1)

    def test_every_company_gets_its_share_of_a_run(self):
        """One company's backlog leaves the other company's single document in the same run."""
        subs = [self._accepted()[1] for _i in range(3)]
        Sub = self.env['ncollection.einvoice.submission']
        with patch.object(type(self.provider), '_nc_poll_batch', lambda provider: 2), trap_jobs() as trap:
            Sub._nc_cron_enqueue_due()
            polls = [job for job in trap.enqueued_jobs if job.method_name == '_nc_job_poll'
                     and job.model_name == Sub._name]
        self.assertEqual(len(polls), 2)
        self.assertTrue(all(job.company_id == self.company.id and job.priority == 20 for job in polls))
        self.assertTrue(all(sub.next_poll_at for sub in subs), 'what did not fit is still due')

    def test_a_failed_status_read_backs_off_and_recovers(self):
        _record, submission = self._accepted()
        genuine = self.adapter.fetch_status
        self.adapter.fetch_status = refusing(Category.PERMANENT, 'odd')
        waits = []
        for _round in range(7):
            submission._nc_job_poll()
            waits.append((submission.next_poll_at - fields.Datetime.now()).total_seconds())
        self.assertEqual(submission.poll_failures, 7)
        self.assertGreater(waits[-1], 3000)
        self.assertLess(waits[0], 1100)
        self.adapter.fetch_status = genuine
        submission._nc_job_poll()
        self.assertEqual(submission.poll_failures, 0)

    def test_the_last_read_of_the_schedule_survives_one_failure(self):
        """The server was off for weeks: the one read that is still owed is not lost to a failure."""
        _record, submission = self._accepted()
        self.env.cr.execute('UPDATE ncollection_einvoice_submission SET last_attempt_at = %s WHERE id = %s',
                            (fields.Datetime.now() - timedelta(days=90), submission.id))
        submission.invalidate_recordset()
        genuine, self.adapter.fetch_status = self.adapter.fetch_status, refusing(Category.PERMANENT)
        submission._nc_job_poll()
        self.assertTrue(submission.next_poll_at)
        self.adapter.fetch_status = genuine
        submission._nc_job_poll()
        self.assertFalse(submission.next_poll_at)

    def test_missed_cycles_are_made_good_from_the_old_position(self):
        self.provider.write({
            'nc_inbound_cursor': '0', 'nc_inbound_next_at': fields.Datetime.now() - timedelta(days=9)})
        for number in range(3):
            self.adapter.receive('IN-%d' % number, b'<x/>')
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs() as trap:
            Inbound._nc_cron_enqueue()
            self.assertEqual(self._mine(trap, '_nc_job_poll'), 1)
        with trap_jobs() as trap:
            Inbound._nc_job_poll(self.provider.id)
            trap.assert_jobs_count(3, only=Inbound._nc_job_fetch)
        self.assertEqual(self.provider.nc_inbound_cursor, '3')

    def test_the_spread_and_the_growth_of_a_wait(self):
        self.assertTrue(all(810 <= backoff.spread(900, key, 1) <= 990 for key in 'abcdefgh'))
        self.assertGreater(len({backoff.spread(900, key, 1) for key in 'abcdefgh'}), 4)
        self.assertLessEqual(backoff.delay(30, 'k', cap=900), 900)
        self.assertGreaterEqual(backoff.delay(1, 'k', retry_after=5000, cap=900), 5000)


@tagged('post_install', '-at_install')
class TestProviderHold(OperationCase):

    def test_refused_credentials_are_asked_once_not_once_per_document(self):
        first, _t = self._submit(self._validated_einvoice())
        second, _t = self._submit(self._validated_einvoice())
        calls = []
        genuine = self.adapter.submit

        def refuse(request):
            calls.append(request)
            raise contract.AdapterError(Category.AUTHENTICATION, 'login-refused', 'refused', 401)
        self.adapter.submit = refuse
        self.assertEqual(self._run(first), 'attention')
        self.assertEqual(self._run(second), 'held')
        self.assertEqual((len(calls), second.state, second.attempt_count), (1, 'queued', 0))
        self.assertEqual(self._health().failure_kind, 'authentication')
        self.assertEqual(self.env['ncollection.einvoice.inbound']._nc_job_poll(self.provider.id), 'held')
        with self.assertRaises(RetryableJobError):
            self.env['ncollection.einvoice.inbound']._nc_job_fetch(self.provider.id, 'IN-1')
        # the credentials are corrected and somebody restarts the stopped one: everything moves again
        self.adapter.submit = genuine
        with trap_jobs():
            first.einvoice_id.action_retry_submission()
        self.assertEqual(self._run(first), 'accepted')
        self.assertFalse(self._health().failure_kind)
        second.next_attempt_at = fields.Datetime.now()
        self.assertEqual(self._run(second), 'accepted')

    def test_our_own_pace_never_gives_a_document_up(self):
        submission, _t = self._submit(self._validated_einvoice())
        genuine = self.adapter.submit
        self.adapter.submit = lambda request: contract.SubmissionResult(
            status='failed', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            not_stored=True, error=contract.AdapterError(Category.TRANSIENT, 'rate-limited', 'wait'))
        for _round in range(12):
            self.env['ncollection.einvoice.health']._nc_release(self.provider)
            submission.next_attempt_at = fields.Datetime.now()
            self.assertEqual(self._run(submission), 'retry')
        self.adapter.submit = genuine
        self.env['ncollection.einvoice.health']._nc_release(self.provider)
        submission.next_attempt_at = fields.Datetime.now()
        self.assertEqual(self._run(submission), 'accepted')

    def test_a_local_refusal_says_nothing_about_the_provider(self):
        Health = self.env['ncollection.einvoice.health']
        Health._nc_note(self.provider, contract.AdapterError(Category.AUTHENTICATION, '401', 'x', 401))
        for code in contract.LOCAL_CODES:
            Health._nc_note(self.provider, contract.AdapterError(Category.CONFIGURATION, code, 'x'))
        self.assertEqual((self._health().failure_kind, self._health().failures), ('authentication', 1))

    def test_a_large_batch_steps_behind_a_few_documents(self):
        first, trap = self._submit(self._validated_einvoice())
        self.assertEqual(trap.enqueued_jobs[0].priority, 10)
        with patch.object(type(first), 'search_count', lambda *_a, **_k: 100), trap_jobs() as trap:
            first._nc_enqueue()
        self.assertEqual(trap.enqueued_jobs[0].priority, 14)

    def test_too_many_requests_holds_everything_for_as_long_as_asked(self):
        _record, submission = self._accepted()
        self.adapter.fetch_status = refusing(Category.TRANSIENT, '429', 429, 1800)
        submission._nc_job_poll()
        health = self._health()
        self.assertEqual(health.failure_kind, 'rate_limited')
        self.assertGreater(health.hold_until, fields.Datetime.now() + timedelta(minutes=29))
        with trap_jobs() as trap:
            submission.next_poll_at = fields.Datetime.now() - timedelta(minutes=1)
            submission._nc_cron_enqueue_due()
            trap.assert_jobs_count(0)
        # the hold ends by itself
        health.write({'hold_until': fields.Datetime.now() - timedelta(seconds=1)})
        with trap_jobs() as trap:
            submission._nc_cron_enqueue_due()
            trap.assert_jobs_count(1, only=submission._nc_job_poll)

    def test_a_lost_connection_never_stops_a_submission_that_must_be_looked_up(self):
        submission, _t = self._submit(self._validated_einvoice())
        self.env['ncollection.einvoice.health']._nc_note(
            self.provider, contract.AdapterError(Category.TRANSIENT, 'ConnectionError', 'x'))
        self.assertTrue(self.env['ncollection.einvoice.health']._nc_held_until(self.provider))
        self.assertEqual(self._run(submission), 'accepted')

    def test_what_a_failure_says_about_the_provider(self):
        kinds = [(Category.AUTHENTICATION, 'x', 401, 'authentication'), (Category.CONFIGURATION, 'x', None,
                 'configuration'), (Category.TRANSIENT, '429', 429, 'rate_limited'),
                 (Category.TRANSIENT, 'x', 503, 'connectivity'), (Category.TRANSIENT, 'ReadTimeout', None,
                 'connectivity'), (Category.TRANSIENT, 'list-malformed', None, 'unexpected'),
                 (Category.TRANSIENT, 'outcome-unknown', None, None), (Category.REJECTED, 'x', 422, None),
                 (Category.PERMANENT, 'x', 404, None)]
        for category, code, status, kind in kinds:
            self.assertEqual(contract.failure_kind(contract.AdapterError(category, code, 'm', status)), kind, code)

    def test_a_look_for_another_customer_leaves_no_trace(self):
        self.adapter.list_inbound = refusing(Category.AUTHENTICATION, '401', 401)
        self.env['ncollection.einvoice.inbound']._nc_job_poll(self.provider.id, True)
        self.assertFalse(self._health())

    @mute_logger('odoo.sql_db')
    def test_one_row_per_provider_written_by_the_engine_only(self):
        Health = self.env['ncollection.einvoice.health']
        Health._nc_note(self.provider)
        user = self._user_with('health-reader', MANAGER)
        with self.assertRaises(UserError):
            self._health().with_user(user).write({'failures': 3})
        with self.assertRaises(IntegrityError), self.cr.savepoint():
            Health.sudo().create({'provider_id': self.provider.id})


@tagged('post_install', '-at_install')
class TestExplicitDecisions(OperationCase):

    def setUp(self):
        super().setUp()
        self.manager = self._user_with('ops-manager', MANAGER)
        self.operator = self._user_with('ops-operator', OPERATOR)

    def _live(self):
        environment = patch.object(type(self.provider), '_nc_environment', lambda provider: 'fake:production')
        environment.start()
        self.addCleanup(environment.stop)
        self.provider.invalidate_recordset()

    def test_only_the_named_administrator_switches_webhooks_on(self):
        with self.assertRaises(AccessError):
            self.provider.with_user(self.manager).action_nc_webhook_on()
        for vals in ({'nc_webhook_enabled': True}, {'nc_live_key': 'x'}):
            for user in (self.manager, self.operator):
                with self.assertRaises(UserError):
                    self.provider.with_user(user).write(vals)
                with self.assertRaises(UserError):
                    self.provider.with_user(user).create(dict(vals, name='x', company_id=self.company.id))
        self.provider.with_user(self.operator).action_nc_webhook_on()
        self.assertTrue(self.provider.nc_webhook_enabled)
        self.provider.with_user(self.manager).action_nc_webhook_off()
        self.assertFalse(self.provider.nc_webhook_enabled)

    def test_the_right_is_implied_by_nothing_and_no_role_can_carry_it(self):
        group = self.env.ref(OPERATOR)
        self.assertFalse(group.implied_by_ids)
        self.assertIn(group, self.env['ncollection.role']._nc_forbidden_groups())
        self.assertIn(group.id, self.env['ncollection.platform.entry']._nc_proxy_platform_group_ids())

    def test_production_does_nothing_until_it_is_confirmed(self):
        record = self._validated_einvoice()
        self._live()
        self.assertTrue(self.provider.nc_is_live)
        self.assertFalse(self.provider.nc_live_ok)
        with self.assertRaises(UserError):
            record.action_submit()
        Inbound = self.env['ncollection.einvoice.inbound']
        self.assertEqual(Inbound._nc_job_poll(self.provider.id), 'switched off')
        with trap_jobs() as trap:
            Inbound._nc_cron_enqueue()
            self.assertEqual(self._mine(trap, '_nc_job_poll'), 0)
        with self.assertRaises(RetryableJobError):
            Inbound._nc_job_fetch(self.provider.id, 'IN-1')

    def _wizard(self, user, **vals):
        return self.env['ncollection.einvoice.live.wizard'].with_user(user).create(
            dict({'provider_id': self.provider.id, 'typed_tin': '1987654321', 'understood': True}, **vals))

    def test_the_confirmation_is_explicit_complete_and_about_this_company(self):
        record = self._validated_einvoice()
        tests_only = self.provider
        environment = patch.object(type(self.provider), '_nc_environment', lambda provider: (
            '%s:%s' % (tests_only.adapter, 'sandbox' if provider == tests_only else 'production')))
        environment.start()
        self.addCleanup(environment.stop)
        # production is a connection of its own: the one checked and used for tests never becomes it
        old, self.provider = self.provider, self.provider.sudo().create(
            {'name': 'Fake ASP (production)', 'company_id': self.company.id})
        self.env.flush_all()
        self.env.cr.execute('UPDATE ncollection_einvoice_provider SET adapter = %s WHERE id = %s',
                            (old.adapter, self.provider.id))
        self.provider.invalidate_recordset()
        self.provider.state = 'verified'
        with self.assertRaises(AccessError):
            self._wizard(self.manager)
        with self.assertRaises(UserError):  # not verified, taxes not mapped
            self._wizard(self.operator).action_confirm()
        with patch.object(type(self.provider), '_nc_live_problems', lambda provider: []):
            for wrong in ({'typed_tin': '1000000000'}, {'typed_tin': False}, {'understood': False}):
                with self.assertRaises(UserError):
                    self._wizard(self.operator, **wrong).action_confirm()
            self._wizard(self.operator).action_confirm()
        self.provider.invalidate_recordset()
        self.assertTrue(self.provider.nc_live_ok)
        self.assertEqual(self.provider.nc_live_confirmed_by, self.operator)
        mine = self.provider.with_user(self.operator)
        with self.assertRaisesRegex(UserError, 'appointment'):
            mine.action_nc_approve()
        mine.write({'nc_appointment_reference': 'EMT-1', 'nc_appointment_date': fields.Date.today(),
                    'nc_appointment_attachment_ids': [(0, 0, {'name': 'appointment.pdf', 'raw': b'evidence'})]})
        mine.action_nc_approve()
        old.with_user(self.operator).action_nc_drain()
        mine.action_nc_activate()
        self.assertEqual((old.nc_link_state, self.provider.nc_link_state), ('archived', 'active'),
                         'a sandbox brings nothing into the books of a company that is live')
        self.adapter = self._make_adapter(type(self.adapter))
        submission, _t = self._submit(record)
        self.assertEqual(self._run(submission), 'accepted')
        # another company number is another taxpayer's account: it is not asked about this document (it could say, and
        # truthfully, that it does not know it), the administrator is told, and it is followed again once it is back
        self.company.partner_id.nc_tin = '1999999999'
        self.provider.invalidate_recordset()
        self.assertFalse(self.provider.nc_live_ok)
        self.assertEqual(submission._nc_job_poll(), 'poll failed')
        self.assertEqual(self.env['ncollection.einvoice.alert']._nc_findings(self.company)['quarantine'], 1)
        self.assertEqual(submission.state, 'done')
        self.company.partner_id.nc_tin = '1987654321'
        self.provider.invalidate_recordset()
        submission.sudo().next_poll_at = False
        self.assertEqual(submission._nc_job_poll(), 'polled')

    def test_a_queued_document_waits_when_production_is_stopped(self):
        submission, _t = self._submit(self._validated_einvoice())
        self._live()
        self.assertEqual(self._run(submission), 'switched off')
        self.assertEqual(submission.state, 'queued')

    def test_a_restart_needs_the_confirmation_too(self):
        submission, _t = self._submit(self._validated_einvoice())
        self.adapter.submit = refusing(Category.CONFIGURATION, 'c')
        self.assertEqual(self._run(submission), 'attention')
        self._live()
        with self.assertRaises(UserError):
            submission.einvoice_id.action_retry_submission()

    def test_a_copy_or_another_account_confirms_again(self):
        self._live()
        self.provider.nc_live_key = '|'.join(self.provider._nc_live_identity())
        self.assertTrue(self.provider.nc_live_ok)
        self.env['ir.config_parameter'].sudo().set_param('database.uuid', 'a-copy')
        self.provider.invalidate_recordset()
        self.assertFalse(self.provider.nc_live_ok)

    def test_a_confirmation_ends_with_the_account_it_was_given_for(self):
        self.provider.nc_live_key = '|'.join(self.provider._nc_live_identity())
        self.assertTrue(self.provider.nc_live_key)
        identities = iter((['one'], ['two']))
        with patch.object(type(self.provider), '_nc_live_identity', lambda provider: next(identities, ['one'])):
            self.provider.write({'name': 'switched'})
        self.assertFalse(self.provider.nc_live_key, 'back on the first account it must be confirmed again')

    def test_the_owner_cannot_become_the_operator(self):
        owner = self._user_with('ops-owner', 'ncollection_core.group_role_owner')
        with self.assertRaises(AccessError):
            self.operator.with_user(owner)._nc_check_password_target()
        self.operator.with_user(self.env.ref('base.user_root'))._nc_check_password_target()
        self.manager.with_user(owner)._nc_check_password_target()

    def test_the_problems_are_named(self):
        self.config.enabled = False
        self.company.partner_id.nc_tin = False
        self.provider.sudo().state = 'configured'
        problems = ' '.join(self.provider._nc_live_problems())
        for word in ('switched off', 'no TIN', 'not verified'):
            self.assertIn(word, problems)
