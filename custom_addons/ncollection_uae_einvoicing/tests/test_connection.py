# -*- coding: utf-8 -*-
"""Several providers for one company (models/connection.py, models/settle.py): one sends, none is sent twice, nothing
is asked of the wrong one, and what was sent stays where it was sent."""

import base64
from datetime import timedelta
from unittest.mock import patch

import psycopg2

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.queue_job.tests.common import trap_jobs

from ..lib import adapter_contract as contract
from . import fake_adapter
from .common import GROUP
from .test_credit_notes import REASON
from .test_transport import SECRET, TransportCase

STORE = patch.dict('os.environ', {'NC_EINVOICE_SECRET_KEY': base64.b64encode(b'k' * 32).decode()})
USER, MANAGER, OPERATOR = (GROUP + 'group_einvoice_' + name for name in ('user', 'manager', 'operator'))


class SecondFake(fake_adapter.FakeAdapter):
    """Another provider. Its document IDs are THE SAME as the first one's: an ID means something at its own only."""
    code = 'nc_test_second'

    def check_connection(self):
        return '0235:second'


class BlindFake(fake_adapter.FakeAdapter):
    """A provider that can neither prove an absence nor take a credit note, and delivers nothing."""
    code = 'nc_test_blind'
    CAPABILITIES = frozenset({'submit_invoice'})


class ConnectionCase(TransportCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Provider = cls.env['ncollection.einvoice.provider']
        cls.manager = cls._user_with('conn-manager', MANAGER)
        cls.operator = cls._user_with('conn-operator', OPERATOR)

    @classmethod
    def _user_with(cls, login, group):
        return cls._user(login, [group, 'base.group_user', 'account.group_account_invoice'])

    def setUp(self):
        super().setUp()
        self.adapters = {self.provider.id: self.adapter}
        for cls in (SecondFake, BlindFake):
            contract.register(cls)
            self.addCleanup(contract.unregister, cls.code)
        patcher = patch.object(type(self.env['ncollection.einvoice']), '_nc_adapter',
                               lambda _self, provider: self.adapters[provider.id])
        patcher.start()
        self.addCleanup(patcher.stop)

    def _connection(self, cls=SecondFake, company=None, approve=True, **vals):
        record = self.Provider.sudo().create(
            dict({'name': cls.code, 'company_id': (company or self.company).id}, **vals))
        self.env.flush_all()
        self.env.cr.execute('UPDATE ncollection_einvoice_provider SET adapter = %s WHERE id = %s',
                            (cls.code, record.id))
        record.invalidate_recordset()
        record.write({'state': 'verified'})
        self.adapters[record.id] = cls(record, lambda name: SECRET)
        if approve:
            record.action_nc_approve()
        return record

    def _switch(self, new, old=None):
        (old or self.provider).sudo().action_nc_drain()
        new.sudo().action_nc_activate()
        return new

    def _sent(self, record=None):
        record = record or self._validated_einvoice()
        submission, _trap = self._submit(record)
        self.assertEqual(self._run(submission), 'accepted')
        return record, submission

    def _due(self, submission):
        submission.sudo().write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1)})

    def _lost(self):
        """A document the provider stored and whose answer never came."""
        _record, submission = self._validated_einvoice(), None
        submission, _trap = self._submit(_record)
        real = self.adapter.submit

        def lose(request):
            real(request)
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'timeout', 'no answer')
        with patch.object(self.adapter, 'submit', lose):
            self.assertEqual(self._run(submission), 'retry')
        self.assertTrue(submission.outcome_unknown)
        return _record, submission


@tagged('post_install', '-at_install')
class TestConnectionLifecycle(ConnectionCase):

    def test_a_new_connection_is_never_in_use_by_itself(self):
        record = self.Provider.with_user(self.manager).create({'name': 'Next', 'company_id': self.company.id})
        self.assertEqual((record.nc_link_state, record.nc_generation), ('staged', 0))
        self.assertEqual(self.Provider._nc_outgoing(self.company), self.provider)
        for vals in ({'nc_link_state': 'active'}, {'nc_generation': 9}, {'nc_bound_account': 'x'},
                     {'nc_auto_activate': True}):
            with self.assertRaises(UserError):
                record.with_user(self.operator).write(vals)
            with self.assertRaises(UserError):
                self.Provider.with_user(self.operator).create(dict(vals, name='x', company_id=self.company.id))
        forged = self.Provider.with_user(self.operator).with_context(
            default_nc_link_state='active', default_nc_generation=5, default_nc_auto_activate=True).create(
                {'name': 'forged', 'company_id': self.company.id})
        self.assertEqual((forged.nc_link_state, forged.nc_generation, forged.nc_auto_activate), ('staged', 0, False))

    def test_the_database_allows_one_outgoing_connection(self):
        second = self._connection()
        for state in ('active', 'draining'):
            with self.assertRaises(psycopg2.errors.UniqueViolation), mute_logger('odoo.sql_db'), \
                    self.env.cr.savepoint():
                self.env.cr.execute('UPDATE ncollection_einvoice_provider SET nc_link_state = %s WHERE id = %s',
                                    (state, second.id))

    def test_only_an_activation_administrator_decides(self):
        second = self._connection(approve=False)
        for record, method in ((second, 'action_nc_approve'), (self.provider, 'action_nc_drain'),
                               (second, 'action_nc_activate'), (second, 'action_nc_archive_connection'),
                               (second, 'action_nc_switch_open'), (self.provider, 'action_nc_withdraw_unsent'),
                               (self.provider, 'action_nc_resume'), (self.provider, 'action_nc_confirm_database'),
                               (second, 'action_nc_review_again')):
            with self.assertRaises(AccessError, msg=method):
                getattr(record.with_user(self.manager), method)()
        with self.assertRaises(AccessError):
            second.with_user(self.manager).write({'nc_appointment_reference': 'I appoint myself'})
        with self.assertRaises(AccessError):
            self.env['ncollection.einvoice.switch.wizard'].with_user(self.manager).create({'candidate_id': second.id})
        second.with_user(self.operator).action_nc_approve()
        self.assertEqual(second.nc_approved_by, self.operator)

    def test_a_connection_of_another_company_is_out_of_reach(self):
        other = self._company('Other Taxpayer LLC', tin='1555555551', trn='155555555100003')
        foreign = self._connection(company=other, approve=False)
        operator = self.operator
        self.assertNotIn(other, operator.company_ids)
        for method in ('action_nc_approve', 'action_nc_drain', 'action_nc_activate'):
            with self.assertRaises(AccessError, msg=method):
                getattr(foreign.with_user(operator), method)()
        event = self.env['ncollection.einvoice.route.event']
        self.assertFalse(event.with_user(operator).search([('provider_id', '=', foreign.id)]))

    def test_an_unchecked_or_unapproved_connection_is_never_used(self):
        second = self._connection(approve=False)
        second.sudo().state = 'configured'
        with self.assertRaisesRegex(UserError, 'has not confirmed'):
            second.action_nc_approve()
        second.sudo().state = 'verified'
        self.provider.action_nc_drain()
        with self.assertRaises(UserError):
            second.action_nc_activate()
        self.assertEqual(second.nc_link_state, 'staged')

    def test_the_identity_of_a_used_connection_never_changes(self):
        self.provider.sudo().write({'nc_appointment_reference': 'recorded once'})
        for vals in ({'adapter': False}, {'nc_appointment_reference': 'later'}):
            with self.assertRaises(UserError, msg=str(vals)), self.env.cr.savepoint():
                self.provider.sudo().write(vals)
            self.provider.invalidate_recordset()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.provider.sudo().unlink()
        draft = self._connection(approve=False)
        draft.unlink()
        self.assertFalse(draft.exists())

    def test_the_history_only_grows(self):
        second = self._switch(self._connection())
        event = second.sudo().nc_route_event_ids[:1]
        self.assertEqual((event.action, event.other_id, event.generation), ('activated', self.provider, 2))
        for call in (lambda: event.write({'detail': 'x'}), event.unlink,
                     lambda: self.env['ncollection.einvoice.route']._nc_of(self.company, 'sandbox').unlink()):
            with self.assertRaises(UserError):
                call()
        with self.assertRaises(UserError):
            self.env['ncollection.einvoice.route'].with_user(self.operator).browse(
                self.env['ncollection.einvoice.route']._nc_of(self.company, 'sandbox').id).write({'generation': 9})

    def test_another_account_is_checked_and_approved_again(self):
        second = self._connection()
        second.sudo().nc_auto_activate = True
        with STORE, patch.object(SecondFake, 'ACCOUNT_SECRETS', ('email',)):
            self.env['ncollection.einvoice.secret'].with_user(self.manager).set_secret(
                second, 'email', 'b@example.com')
        self.assertEqual((second.nc_link_state, second.state, second.nc_auto_activate),
                         ('staged', 'configured', False))
        second.sudo().state = 'verified'
        second.sudo().action_nc_approve()
        self.company.partner_id.nc_tin = '1999999999'
        with self.assertRaisesRegex(UserError, 'has not confirmed'):
            self._switch(second)

    def test_the_account_of_a_used_connection_is_not_deleted(self):
        Secret = self.env['ncollection.einvoice.secret']
        with STORE, patch.object(type(self.adapter), 'ACCOUNT_SECRETS', ()):
            kept = Secret.with_user(self.manager).set_secret(self.provider, 'email', 'a@example.com')
            other = Secret.with_user(self.manager).set_secret(self.provider, 'note', 'x')
        with patch.object(type(self.adapter), 'ACCOUNT_SECRETS', ('email',)):
            with self.assertRaisesRegex(UserError, 'cannot be deleted'):
                kept.with_user(self.manager).unlink()
            other.with_user(self.manager).unlink()
        self.assertIn('deleted: note', self.provider.sudo().nc_route_event_ids.mapped('detail'))

    def test_what_an_administrator_approved_is_not_deleted(self):
        second = self._connection()
        with self.assertRaisesRegex(UserError, 'never deleted'):
            second.with_user(self.manager).unlink()

    def test_the_appointment_is_unchangeable_once_recorded_and_belongs_to_this_connection(self):
        elsewhere = self.env['ir.attachment'].sudo().create({
            'name': 'other.pdf', 'raw': b'other', 'res_model': 'ncollection.einvoice.route.event',
            'res_id': self.provider._nc_note_event('changed').id})
        second = self._connection(approve=False)
        second.sudo().write({'nc_appointment_reference': 'R1', 'nc_appointment_date': fields.Date.today(),
                             'nc_appointment_attachment_ids': [(6, 0, elsewhere.ids)]})
        kept = second.sudo().nc_appointment_attachment_ids
        self.assertNotEqual(kept, elsewhere, 'a copy of its own')
        self.assertEqual(kept.raw, b'other')
        with self.assertRaises(UserError):
            kept.write({'raw': b'forged'})
        # a connection taken over from the earlier version may get its appointment once
        self.provider.with_user(self.operator).write({'nc_appointment_reference': 'late', 'nc_appointment_date':
                                                      fields.Date.today()})
        with self.assertRaisesRegex(UserError, 'do not change'):
            self.provider.with_user(self.operator).write({'nc_appointment_reference': 'later'})

    def test_a_credential_change_is_recorded_without_its_value(self):
        with STORE:
            self.env['ncollection.einvoice.secret'].with_user(self.manager).set_secret(
                self.provider.with_user(self.manager), 'password', 'very-secret-value')
        event = self.provider.sudo().nc_route_event_ids[:1]
        self.assertEqual((event.action, event.detail, event.actor_id), ('credential', 'password', self.manager))

    def test_the_account_of_a_used_connection_is_fixed_and_its_password_is_not(self):
        Secret = self.env['ncollection.einvoice.secret']
        with STORE, patch.object(fake_adapter.FakeAdapter, 'ACCOUNT_SECRETS', ('email',)):
            with self.assertRaises(UserError):
                Secret.set_secret(self.provider, 'email', 'other@example.com')
            Secret.set_secret(self.provider, 'password', 'renewed')
            draft = self._connection(approve=False)
            Secret.set_secret(draft, 'email', 'first@example.com')

    def test_the_module_of_a_used_connection_stays(self):
        module = self.env['ir.module.module'].search([('name', '=', 'ncollection_uae_einvoicing')])
        for method in ('button_uninstall', 'module_uninstall'):
            with self.assertRaisesRegex(UserError, 'cannot be uninstalled'):
                getattr(module, method)()

    def test_the_generic_check_verifies_and_tells_why_not(self):
        second = self._connection(approve=False)
        second.sudo().state = 'draft'
        with trap_jobs() as trap:
            second.with_user(self.manager).action_nc_check()
            trap.assert_jobs_count(1, only=second._nc_job_check)
        self.assertEqual(second._nc_job_check(), 'ok')
        self.assertEqual((second.state, second.nc_check, second.asp_participant_id), ('verified', 'ok', '0235:second'))
        with patch.object(SecondFake, 'check_connection', fake_adapter.FakeAdapter.check_connection):
            self.assertEqual(second._nc_job_check(), 'failed')
        self.assertEqual((second.state, second.nc_check), ('configured', 'failed'))
        self.assertEqual(second.nc_link_state, 'staged', 'a check never puts anything to use')


@tagged('post_install', '-at_install')
class TestSwitch(ConnectionCase):

    def test_from_one_provider_to_another_and_back(self):
        first, first_sub = self._sent()
        second = self._switch(self._connection())
        self.assertEqual((self.provider.nc_link_state, self.provider.nc_replaced_by_id), ('retired', second))
        other, other_sub = self._sent()
        self.assertEqual((other_sub.provider_id, other_sub.route_generation), (second, 2))
        self.assertEqual(first_sub.asp_document_id, other_sub.asp_document_id,
                         'the same document ID at two providers: two documents')
        self.assertEqual((self.adapter.calls, self.adapters[second.id].calls), (1, 1))
        # the old document is still asked about where it was sent, and only there
        with trap_jobs(), patch.object(self.adapters[second.id], 'fetch_status', side_effect=AssertionError):
            first_sub._nc_job_poll()
        self.assertTrue(first_sub.last_synced_at)
        self.assertFalse(first_sub.error_code)
        # and back: a new generation, never the old one again
        self.provider.sudo().action_nc_approve()
        self._switch(self.provider, old=second)
        self.assertEqual((self.provider.nc_generation, second.nc_link_state), (3, 'retired'))
        _third, third_sub = self._sent()
        self.assertEqual((third_sub.provider_id, third_sub.route_generation), (self.provider, 3))
        self.assertEqual((first.asp_reference, other.asp_reference), (
            first_sub.asp_document_id, other_sub.asp_document_id))

    def test_while_changing_nothing_new_is_accepted_and_the_queue_is_sent(self):
        waiting, _trap = self._submit(self._validated_einvoice())
        late = self._validated_einvoice()
        self.provider.with_user(self.operator).action_nc_drain()
        with self.assertRaisesRegex(UserError, 'being changed'):
            late.action_submit()
        second = self._connection()
        with self.assertRaisesRegex(UserError, 'still to be sent'):
            second.action_nc_activate()
        self.assertEqual(self._run(waiting), 'accepted')
        second.action_nc_activate()
        submission, _trap = self._submit(late)
        self.assertEqual(submission.provider_id, second)

    def test_a_sandbox_is_not_read_any_more_once_production_is_used(self):
        live = self._connection(approve=False)
        environment = patch.object(type(self.provider), '_nc_environment', lambda provider: (
            '%s:%s' % (provider.adapter, 'production' if provider == live else 'sandbox')))
        environment.start()
        self.addCleanup(environment.stop)
        live.write({'nc_appointment_reference': 'E1', 'nc_appointment_date': fields.Date.today(),
                    'nc_appointment_attachment_ids': [(0, 0, {'name': 'e.pdf', 'raw': b'e'})],
                    'nc_live_key': '|'.join(live._nc_live_identity())})
        live.action_nc_approve()
        self.provider.sudo().nc_webhook_enabled = True
        self._switch(live)
        self.assertEqual((self.provider.nc_link_state, self.provider.nc_webhook_enabled), ('archived', False))
        self.assertFalse(self.provider._nc_ready())
        with trap_jobs() as trap:
            self.env['ncollection.einvoice.inbound']._nc_cron_enqueue()
            self.assertFalse([job for job in trap.enqueued_jobs if self.provider.id in job.args])

    def test_a_replaced_connection_is_followed_while_it_is_approved_again(self):
        _record, submission = self._sent()
        self._switch(self._connection())
        self.provider.sudo().action_nc_approve()
        self.assertTrue(self.provider._nc_ready())
        submission.sudo().next_poll_at = fields.Datetime.now() - timedelta(minutes=1)
        with trap_jobs() as trap:
            self.env['ncollection.einvoice.submission']._nc_cron_enqueue_due()
            self.assertIn('_nc_job_poll', [job.method_name for job in trap.enqueued_jobs])

    def test_what_an_ended_connection_never_sent_is_not_restarted(self):
        submission, _trap = self._submit(self._validated_einvoice())
        submission.sudo().write({'state': 'dead'})
        submission.einvoice_id._transition('submission_state', 'permanent_failure', 'test')
        self._switch(self._connection())
        with self.assertRaisesRegex(UserError, 'not in use any more'):
            submission.einvoice_id.with_user(self.manager).action_retry_submission()
        self.assertEqual(self.provider.nc_unsent_count, 1)
        self.provider.sudo().action_nc_withdraw_unsent()
        again, _trap = self._submit(submission.einvoice_id)
        self.assertEqual(self._run(again), 'accepted')

    def test_a_change_can_be_cancelled(self):
        self.provider.with_user(self.operator).action_nc_drain()
        self.provider.with_user(self.operator).action_nc_resume()
        self._sent()
        self.assertEqual(self.provider.nc_generation, 1)

    def test_the_connection_in_use_is_never_replaced_without_finishing(self):
        with self.assertRaisesRegex(UserError, 'Start the change'):
            self._connection().action_nc_activate()

    def test_an_unknown_outcome_holds_the_change(self):
        record, submission = self._lost()
        self.provider.sudo().action_nc_drain()
        second = self._connection()
        with self.assertRaisesRegex(UserError, 'outcome is unknown'):
            second.action_nc_activate()
        self.assertFalse(submission._nc_withdraw(), 'it may have left')
        # the provider is asked, answers that it holds the document, and the change goes on
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(self.adapter.calls, 1)
        second.action_nc_activate()
        self.assertEqual(record.asp_reference, submission.asp_document_id)

    def test_a_job_of_the_old_connection_never_sends(self):
        """The worst case: the switch happened although a document was waiting (here: forced in the database)."""
        submission, _trap = self._submit(self._validated_einvoice())
        second = self._connection()
        self.env.flush_all()
        self.env.cr.execute("UPDATE ncollection_einvoice_provider SET nc_link_state = 'retired' WHERE id = %s",
                            (self.provider.id,))
        self.env.cr.execute("UPDATE ncollection_einvoice_provider SET nc_link_state = 'active', nc_generation = 2, "
                            "nc_bound_adapter = adapter, nc_bound_account = '1987654321' WHERE id = %s", (second.id,))
        self.env.cr.execute('UPDATE ncollection_einvoice_route SET active_id = %s, generation = 2 '
                            'WHERE company_id = %s', (second.id, self.company.id))
        self.env.invalidate_all()
        self.assertEqual(self._run(submission), 'attention')
        self.assertEqual((submission.error_code, submission.outcome_unknown), ('stale-route', False))
        self.assertEqual((self.adapter.calls, self.adapters[second.id].calls), (0, 0))
        # a person takes it back and sends the same document through the connection in use
        record = submission.einvoice_id
        identity = (record.uuid, record.xml_sha256, submission.idempotency_key)
        self.provider.sudo().action_nc_withdraw_unsent()
        self.assertEqual((submission.state, record.submission_state, record.locked),
                         ('withdrawn', 'not_submitted', False))
        again, _trap = self._submit(record)
        self.assertNotEqual(again, submission)
        self.assertEqual((record.uuid, record.xml_sha256, again.idempotency_key), identity)
        self.assertEqual(self._run(again), 'accepted')
        self.assertEqual((again.provider_id, self.adapters[second.id].calls), (second, 1))
        self.assertEqual(self._run(submission), 'nothing to do (withdrawn)')

    def test_a_switch_waits_for_no_document_on_its_way(self):
        route = self.env['ncollection.einvoice.route']._nc_of(self.company, 'sandbox')
        real = self.env.cr.execute

        def busy(query, params=None, *args, **kwargs):
            if 'FOR UPDATE NOWAIT' in str(query) and 'einvoice_route' in str(query):
                raise psycopg2.errors.LockNotAvailable()
            return real(query, params, *args, **kwargs)
        with patch.object(self.env.cr, 'execute', busy), self.assertRaisesRegex(UserError, 'being sent'):
            route._nc_lock()

    def test_what_a_submission_was_sent_as_never_changes(self):
        _record, submission = self._sent()
        second = self._connection()
        for vals in ({'provider_id': second.id}, {'route_generation': 7}, {'account_key': 'x'},
                     {'environment': 'y'}, {'xml_sha256': '0' * 64}, {'idempotency_key': 'k'},
                     {'fiscal_key': False}, {'tenant_key': 'z'}):
            with self.assertRaises(UserError, msg=str(vals)):
                submission.sudo().write(vals)

    def test_another_account_is_neither_asked_nor_used(self):
        submission, _trap = self._submit(self._validated_einvoice())
        with patch.object(type(self.provider), '_nc_account_key', lambda self: 'somebody else'):
            self.assertEqual(self._run(submission), 'attention')
            self.assertEqual(submission.error_code, 'account-changed')
        self.assertEqual(self.adapter.calls, 0)

    def test_a_copy_of_the_database_sends_nothing(self):
        submission, _trap = self._submit(self._validated_einvoice())
        waiting = self._validated_einvoice()
        self.env['ir.config_parameter'].sudo().set_param('database.uuid', 'a-copy')
        self.assertEqual(self._run(submission), 'attention')
        self.assertIn(submission.error_code, ('other-scope', 'stale-route'))
        self.assertEqual(self.adapter.calls, 0)
        self.provider.invalidate_recordset()
        self.assertTrue(self.provider.nc_foreign_database)
        with self.assertRaisesRegex(UserError, 'renamed or copied'):
            waiting.action_submit()
        self.assertTrue(submission._nc_withdraw())
        self.provider.with_user(self.operator).action_nc_confirm_database()
        self.assertEqual(self.provider.nc_generation, 2)
        self._sent(waiting)

    def test_the_wizard_shows_and_does_it(self):
        self._submit(self._validated_einvoice())
        second = self._connection()
        wizard = self.env['ncollection.einvoice.switch.wizard'].with_user(self.operator).create(
            {'candidate_id': second.id})
        self.assertEqual((wizard.current_id, wizard.pending_count), (self.provider, 1))
        self.assertIn('still to be sent', wizard.blockers)
        wizard.action_drain()
        self.assertEqual(self.provider.nc_link_state, 'draining')
        self.provider.action_nc_withdraw_unsent()
        wizard.invalidate_recordset()
        self.assertFalse(wizard.blockers)
        with self.assertRaisesRegex(UserError, 'Type the TIN'):
            wizard.action_switch()
        wizard.typed_tin = '1987654321'
        wizard.action_switch()
        self.assertEqual((second.nc_link_state, second.nc_activated_by), ('active', self.operator))

    def test_archiving_waits_for_the_answers(self):
        _record, submission = self._sent()
        self._switch(self._connection())
        with self.assertRaisesRegex(UserError, 'wait for an answer'):
            self.provider.action_nc_archive_connection()
        submission.sudo().next_poll_at = False
        self.provider.action_nc_archive_connection()
        self.assertEqual(self.provider.nc_link_state, 'archived')
        self.assertTrue(submission.exists() and self.provider.exists())

    def test_two_companies_use_two_providers_at_once(self):
        other = self._company('Second Taxpayer LLC', tin='1777777771', trn='177777777100003',
                              registry='112345678911111')
        second = self._connection(company=other)
        second.action_nc_activate()
        self.assertEqual(self.Provider._nc_outgoing(self.company | other), self.provider | second)
        _record, submission = self._sent()
        self.assertEqual((submission.provider_id, self.adapters[second.id].calls), (self.provider, 0))
        with self.assertRaises(psycopg2.errors.UniqueViolation), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.env.cr.execute('INSERT INTO ncollection_einvoice_route (company_id, environment, generation) '
                                "VALUES (%s, 'sandbox', 1)", (other.id,))


@tagged('post_install', '-at_install')
class TestFiscalIdentity(ConnectionCase):

    def test_one_number_of_one_taxpayer_is_submitted_once(self):
        """Whatever connection: here the same number reaches the engine a second time through another record."""
        _record, submission = self._sent()
        self._switch(self._connection())
        twin = self._validated_einvoice()
        self.env.flush_all()
        self.env.cr.execute('UPDATE ncollection_einvoice SET invoice_number = %s WHERE id = %s',
                            (submission.einvoice_id.invoice_number, twin.id))
        twin.invalidate_recordset()
        with self.assertRaises(psycopg2.errors.UniqueViolation), mute_logger('odoo.sql_db'), \
                self.env.cr.savepoint():
            twin.action_submit()
            self.env.flush_all()

    def test_an_unsupported_document_is_refused_before_anything_is_queued(self):
        self._switch(self._connection(BlindFake))
        _record, submission = self._sent()
        self.assertEqual(submission.provider_id.adapter, 'nc_test_blind')
        note = self._credit_note_of(submission)
        with self.assertRaisesRegex(UserError, 'not known to accept'):
            note.action_submit()
        self.assertFalse(note.submission_ids)

    def _credit_note_of(self, submission):
        move = submission.einvoice_id.move_id
        note = move._reverse_moves([{'invoice_date': move.invoice_date, 'ref': 'returned'}])
        note.action_post()
        record = self._einvoice(note, credit_reason=REASON)
        record.action_prepare()
        record.action_generate_xml()
        return self._validated(record)

    def test_a_credit_note_of_a_document_sent_elsewhere_is_confirmed_by_a_person(self):
        _record, original = self._sent()
        second = self._switch(self._connection())
        note = self._credit_note_of(original)
        self.assertEqual(note.foreign_original_id, original)
        with self.assertRaisesRegex(UserError, 'confirms the reference first'):
            note.action_submit()
        clerk = self._user_with('conn-clerk', USER)
        with self.assertRaises(AccessError):
            note.with_user(clerk).action_confirm_foreign_original()
        note.with_user(self.manager).action_confirm_foreign_original()
        submission, _trap = self._submit(note)
        self.assertEqual((submission.provider_id, submission.origin_id), (second, original))
        self.assertIn('foreign_original_confirmed', note.history_ids.mapped('event'))
        # taken back, and a third provider: the manager's word was about the second one. A correction asks as well
        self.assertTrue(submission._nc_withdraw())
        self.provider.sudo().action_nc_approve()
        self._switch(self.provider, old=second)
        self.assertFalse(note.foreign_original_confirmed_by)
        self.assertEqual(original.provider_id, self.provider)

    def test_no_absence_proof_means_a_person_decides(self):
        blind = self._switch(self._connection(BlindFake))
        self.adapter = self.adapters[blind.id]
        record, submission = self._lost()
        self.adapter.by_key.clear()
        self._due(submission)
        self.assertEqual(self._run(submission), 'attention')
        self.assertEqual((submission.error_code, submission.outcome_unknown), ('absence-unproven', True))
        self.assertEqual(self.adapter.calls, 1)
        with self.assertRaises(AccessError):
            submission.with_user(self.manager)._nc_settle('absent', None, 'letter 1', self._statement(self.manager))
        with self.assertRaises(UserError):
            submission.with_user(self.operator)._nc_settle('absent', None, ' ', self._statement(self.operator))
        submission.with_user(self.operator)._nc_settle('absent', None, 'letter 1', self._statement(self.operator))
        self.assertFalse(submission.outcome_unknown)
        evidence = record.history_ids.filtered(lambda row: row.event == 'settled_by_evidence')
        self.assertTrue(evidence.attachment_id)
        with self.assertRaises(UserError):
            evidence.attachment_id.sudo().write({'raw': b'forged'})
        record.with_user(self.manager).action_retry_submission()
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')

    def test_a_corrected_credit_note_still_names_its_invoice(self):
        _record, original = self._sent()
        second = self._switch(self._connection())
        note = self._credit_note_of(original)
        note.with_user(self.manager).action_confirm_foreign_original()
        refused, _trap = self._submit(note)
        self.adapters[second.id].outcome = 'rejected'
        self.env.flush_all()
        refused.sudo().write({'state': 'rejected'})
        for state in ('submitting', 'asp_rejected'):
            note._transition('submission_state', state, 'test')
        correction = note._nc_create_correction()
        self.assertEqual(correction._nc_original_submissions(), (original, refused))
        self.assertEqual(correction.foreign_original_id, original)
        with self.assertRaisesRegex(UserError, 'confirms the reference first'):
            correction._nc_foreign_origin(second)

    def _statement(self, user):
        return self.env['ir.attachment'].with_user(user).create({'name': 'statement.txt', 'raw': b'we hold nothing'})

    def test_written_evidence_that_the_provider_holds_it(self):
        record, submission = self._lost()
        submission.with_user(self.operator)._nc_settle('held', 'FAKE-000001', 'letter 2',
                                                       self._statement(self.operator))
        self.assertEqual((submission.state, record.submission_state, record.asp_reference),
                         ('done', 'asp_accepted', 'FAKE-000001'))
        self.assertEqual(self.adapter.calls, 1)

    def test_one_negative_answer_is_no_proof(self):
        _record, submission = self._lost()
        self.adapter.by_key.clear()  # the provider's list lags behind, or it truly lost the document
        self.env.flush_all()
        self.env.cr.execute("UPDATE ncollection_einvoice_submission_send SET at = at - interval '1 hour' "
                            'WHERE submission_id = %s', (submission.id,))
        self._due(submission)
        self.assertEqual(self._run(submission), 'retry')
        self.assertEqual((submission.absence_checks, self.adapter.calls), (1, 1))
        self._due(submission)
        self.assertEqual(self._run(submission), 'retry', 'asked again at once: still one answer')
        self.assertEqual((submission.absence_checks, self.adapter.calls), (1, 1))
        submission.sudo().absence_checked_at = fields.Datetime.now() - timedelta(minutes=6)
        self._due(submission)
        self.assertEqual(self._run(submission), 'accepted')
        self.assertEqual(self.adapter.calls, 2)


@tagged('post_install', '-at_install')
class TestLegacyAdoption(ConnectionCase):

    def _legacy(self, **vals):
        """The provider record and its submission as the one-provider version left them."""
        self.env.flush_all()
        self.env.cr.execute('DELETE FROM ncollection_einvoice_route_event; DELETE FROM ncollection_einvoice_route')
        self.env.cr.execute("UPDATE ncollection_einvoice_provider SET nc_link_state = 'staged', nc_generation = 0, "
                            'nc_bound_adapter = NULL, nc_bound_environment = NULL, nc_bound_account = NULL')
        self.env.cr.execute('UPDATE ncollection_einvoice_submission SET route_generation = 0, account_key = NULL, '
                            'tenant_key = NULL, fiscal_key = NULL')
        for name, value in vals.items():
            self.env.cr.execute('UPDATE ncollection_einvoice_provider SET %s = %%s WHERE id = %%s' % name,
                                (value, self.provider.id))
        self.env.invalidate_all()

    def test_a_provable_record_goes_on_and_twice_changes_nothing(self):
        record, submission = self._sent()
        waiting, _trap = self._submit(self._validated_einvoice())
        self._legacy()
        counts = self.Provider._nc_adopt_legacy()
        self.assertGreaterEqual(counts['active'], 1)
        self.assertEqual((self.provider.nc_link_state, self.provider.nc_generation), ('active', 1))
        self.assertEqual((submission.route_generation, bool(submission.fiscal_key)), (1, True))
        before = self.env['ncollection.einvoice.route.event'].sudo().search_count([])
        self.assertEqual(set(self.Provider._nc_adopt_legacy().values()), {0})
        self.assertEqual(self.env['ncollection.einvoice.route.event'].sudo().search_count([]), before)
        self.assertEqual(self._run(waiting), 'accepted', 'what was queued before the upgrade is sent after it')
        self.assertEqual(self.adapter.calls, 2)
        self.assertTrue(record.asp_reference)

    def test_a_doubtful_record_is_set_aside(self):
        _record, submission = self._sent()
        self._legacy(nc_inbound_environment='other:production')
        self.assertEqual(self.Provider._nc_adopt_legacy()['quarantined'], 1)
        self.assertEqual(self.provider.nc_link_state, 'quarantined')
        self.assertFalse(self.provider._nc_ready())
        self.assertFalse(self.Provider._nc_outgoing(self.company))
        with self.assertRaises(UserError):
            self._validated_einvoice().action_submit()
        self.assertTrue(submission.exists())
        self.assertEqual(self.env['ncollection.einvoice.alert']._nc_findings(self.company)['quarantine'], 1)
        self.env.cr.execute('UPDATE ncollection_einvoice_provider SET nc_inbound_environment = NULL WHERE id = %s',
                            (self.provider.id,))
        self.provider.invalidate_recordset()
        self.provider.with_user(self.operator).action_nc_review_again()
        self.assertEqual((self.provider.nc_link_state, submission.route_generation), ('active', 1))

    def test_what_was_never_confirmed_or_used_is_not_put_to_use(self):
        self._legacy(state='configured')
        self.assertEqual(self.Provider._nc_adopt_legacy()['active'], 0)
        self.assertEqual((self.provider.nc_link_state, self.provider.nc_generation), ('staged', 0))

    def test_what_was_set_aside_keeps_its_numbers_and_holds_the_next_provider(self):
        _record, submission = self._sent()
        waiting, _trap = self._submit(self._validated_einvoice())
        self._legacy(nc_inbound_environment='other:production')
        self.Provider._nc_adopt_legacy()
        self.assertEqual((bool(submission.fiscal_key), submission.route_generation), (True, 0))
        second = self._connection(approve=False)
        with self.assertRaisesRegex(UserError, 'still to be sent'):
            second.action_nc_approve()
        self.provider.sudo().action_nc_withdraw_unsent()
        self.assertEqual(waiting.state, 'withdrawn')
        second.action_nc_approve()
        second.action_nc_activate()
        self.env.cr.execute('UPDATE ncollection_einvoice_provider SET nc_inbound_environment = NULL WHERE id = %s',
                            (self.provider.id,))
        self.provider.invalidate_recordset()
        with self.assertRaisesRegex(UserError, 'put to use since'):
            self.provider.with_user(self.operator).action_nc_review_again()
        self.assertEqual(second.nc_link_state, 'active')

    def test_a_connection_prepared_under_this_version_is_not_legacy(self):
        draft = self._connection(approve=False)
        self.Provider._nc_adopt_legacy()
        self.assertEqual(draft.nc_link_state, 'staged')


@tagged('post_install', '-at_install')
class TestConnectionMonitoring(ConnectionCase):

    def test_what_a_change_of_provider_can_leave_behind(self):
        find = self.env['ncollection.einvoice.alert']._nc_findings
        _record, submission = self._sent()
        self.assertFalse({'route', 'drain', 'old_access', 'quarantine'} & set(find(self.company)))
        self.provider.sudo().action_nc_drain()
        self.env.flush_all()
        self.env.cr.execute("UPDATE ncollection_einvoice_route_event SET at = at - interval '2 days'")
        self.env.invalidate_all()
        self.assertEqual(find(self.company)['drain'], 1)
        self._connection().action_nc_activate()
        self.assertNotIn('drain', find(self.company))
        self.env['ncollection.einvoice.health']._nc_note(
            self.provider, contract.AdapterError(contract.ErrorCategory.AUTHENTICATION, 'expired', 'x'))
        self.assertEqual(find(self.company)['old_access'], 1)
        self.assertTrue(submission.next_poll_at)
