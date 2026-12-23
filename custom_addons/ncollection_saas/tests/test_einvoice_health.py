# -*- coding: utf-8 -*-
"""The platform's e-invoicing overview: numbers only, one to-do per tenant, recovery, and who may ask."""
from unittest.mock import patch

from urllib3.exceptions import ReadTimeoutError

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.queue_job.tests.common import trap_jobs

from .test_tenant_admin import ENV, MODULE, PLATFORM_GROUP, _reply

CRITICAL = {'alerts': [
    {'kind': 'inbound_review', 'severity': 'warning', 'count': 4, 'companies': 1, 'since': '2026-12-01 00:00:00'},
    {'kind': 'authentication', 'severity': 'critical', 'count': 1, 'companies': 1, 'since': '2026-12-01 00:00:00'}],
    'providers': 2, 'live': 1, 'webhooks': 0, 'oldest_sync': '2026-12-01 08:00:00', 'monitor_ran_at': False}


@tagged('post_install', '-at_install')
class TestEinvoiceHealth(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        internal, group = cls.env.ref('base.group_user').id, cls.env.ref(PLATFORM_GROUP).id
        cls.alice, cls.bob, cls.clerk = cls.env['res.users'].create([
            {'name': name, 'login': 'eih_%s' % name, 'group_ids': [(6, 0, groups)]}
            for name, groups in (('alice', [internal, group]), ('bob', [internal, group]), ('clerk', [internal]))])
        Tenant = cls.env['ncollection.tenant'].with_user(cls.env.ref('base.user_root'))
        cls.atlas, cls.unbuilt = Tenant.create([
            {'company_name': 'Atlas', 'database_name': 'atlaseih', 'database_status': 'ready', 'status': 'active',
             'platform_admin_ids': [(6, 0, cls.alice.ids)]},
            {'company_name': 'Unbuilt', 'database_name': 'unbuilteih', 'database_status': 'not_provisioned',
             'status': 'trial', 'platform_admin_ids': [(6, 0, cls.alice.ids)]}])

    def setUp(self):
        super().setUp()
        entitled = patch.object(type(self.atlas), '_nc_effective_module_list',
                                lambda tenant: ['ncollection_uae_einvoicing'] if tenant == self.atlas else [])
        entitled.start()
        self.addCleanup(entitled.stop)

    def _read(self, payload, status=200):
        with patch.dict('os.environ', ENV), \
                patch(MODULE + '.requests.post', return_value=_reply(payload, status)) as p:
            self.atlas._nc_job_einvoice_health()
        return p

    def test_numbers_are_kept_and_one_to_do_is_opened_and_closed(self):
        post = self._read(CRITICAL)
        self.assertTrue(post.call_args.args[0].endswith('/einvoice_health'))
        self.assertEqual(self.atlas.nc_einvoice_state, 'critical')
        self.assertEqual(self.atlas.nc_einvoice_summary.splitlines(), [
            '● credentials refused: 1', '○ received e-invoices waiting for review: 4'])
        self.assertEqual(self.atlas.nc_einvoice_live, 1)
        first = self.atlas.nc_einvoice_activity_id
        self.assertTrue(first)
        self._read(CRITICAL)
        self.assertEqual(self.atlas.nc_einvoice_activity_id, first, 'the same problem is told once')
        self._read(dict(CRITICAL, alerts=[]))
        self.assertEqual((self.atlas.nc_einvoice_state, self.atlas.nc_einvoice_summary), ('ok', False))
        self.assertFalse(self.atlas.nc_einvoice_activity_id)

    def test_a_tenant_that_cannot_be_read_is_not_healthy(self):
        self._read(dict(CRITICAL, alerts=[]))
        for payload, status in (({}, 404), ({}, 500), ({'alerts': 'x'}, 200), ([], 200)):
            with self.assertLogs('odoo.addons.ncollection_saas.models.einvoice_health', 'WARNING'):
                self._read(payload, status)
            self.assertEqual(self.atlas.nc_einvoice_state, 'unreachable')
        self.assertTrue(self.atlas.nc_einvoice_activity_id)
        self._read(dict(CRITICAL, alerts=[]))
        with mute_logger('odoo.addons.ncollection_saas.models.einvoice_health'):
            self._read({}, 404)
        self.assertFalse(self.atlas.nc_einvoice_activity_id, 'one failed read is not an incident')

    def test_a_hostile_answer_leaves_numbers_only(self):
        rows = [{'kind': 'Secret Buyer LLC\n● forged\x00', 'severity': 'warning', 'count': 10 ** 30},
                {'kind': ['x'], 'severity': 'critical', 'count': True}]
        self._read(dict(CRITICAL, alerts=rows, live=3 * 10 ** 9, webhooks='7'))
        self.assertEqual(self.atlas.nc_einvoice_summary.splitlines(), ['● other problems: 0', '○ other problems: 0'])
        self.assertEqual((self.atlas.nc_einvoice_live, self.atlas.nc_einvoice_webhooks), (0, 0))

    def test_a_company_nobody_could_check_is_not_good_news(self):
        self._read(dict(CRITICAL, alerts=[], failed_checks=2))
        self.assertEqual((self.atlas.nc_einvoice_state, self.atlas.nc_einvoice_summary),
                         ('warning', '○ companies that could not be checked: 2'))

    def test_a_reply_that_breaks_off_is_not_healthy(self):
        reply = _reply({})
        for error in (ReadTimeoutError(None, None, 'x'), ConnectionResetError()):
            reply.raw.read.side_effect = error
            with patch.dict('os.environ', ENV), patch(MODULE + '.requests.post', return_value=reply), \
                    mute_logger('odoo.addons.ncollection_saas.models.tenant_admin'):
                self.assertEqual(self.atlas._nc_job_einvoice_health(), 'unreachable')

    def test_the_numbers_are_the_platforms_only(self):
        self._read(CRITICAL)
        with self.assertRaises(AccessError):
            self.atlas.with_user(self.clerk).read(['nc_einvoice_state'])
        fields = self.env['ncollection.tenant'].with_user(self.clerk).fields_get()
        self.assertFalse([name for name in fields if name.startswith('nc_einvoice_')])

    def test_the_schedule_asks_the_entitled_only(self):
        with trap_jobs() as trap:
            self.env['ncollection.tenant']._cron_einvoice_health()
            trap.assert_jobs_count(1)
            trap.assert_enqueued_job(self.atlas._nc_job_einvoice_health)
        self.atlas.nc_einvoice_state = 'critical'
        with patch.object(type(self.atlas), '_nc_effective_module_list', lambda tenant: []), trap_jobs() as trap:
            self.env['ncollection.tenant']._cron_einvoice_health()
            trap.assert_jobs_count(0)
        self.assertFalse(self.atlas.nc_einvoice_state)

    def test_a_person_needs_the_tenants_allow_list(self):
        for user in (self.bob, self.clerk):
            with self.assertRaises(AccessError):
                self.atlas.with_user(user).action_einvoice_health()
        with patch.dict('os.environ', ENV), patch(MODULE + '.requests.post', return_value=_reply(CRITICAL)):
            self.atlas.with_user(self.alice).action_einvoice_health()
        self.assertEqual(self.atlas.nc_einvoice_state, 'critical')
        with self.assertRaises(UserError):
            self.unbuilt.with_user(self.alice).action_einvoice_health()
