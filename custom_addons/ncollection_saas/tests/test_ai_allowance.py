# -*- coding: utf-8 -*-
"""The AI assistant's monthly allowance, decided on the platform and pushed to the company."""
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ncollection_saas.models.ai_allowance import DEFAULT_PARAM


@tagged('post_install', '-at_install')
class TestAiAllowance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_param('ncollection_saas.base_domain', 'example.com')
        cls.env['ir.config_parameter'].sudo().set_param(DEFAULT_PARAM, False)
        cls.Tenant = cls.env['ncollection.tenant'].with_user(cls.env.ref('base.user_root'))
        cls.tenant, cls.other = cls.Tenant.create([
            {'company_name': 'Ai %s' % name, 'database_name': 'aiallow%s' % name, 'database_status': 'ready',
             'status': 'active'} for name in ('a', 'b')])
        for tenant in cls.tenant | cls.other:
            cls.env['ncollection.tenant.module.override'].with_user(cls.env.ref('base.user_root')).create({
                'tenant_id': tenant.id, 'module_name': 'ncollection_ai', 'mode': 'enable', 'reason': 'test'})

    def _accept(self, tenant=None, **usage):
        (tenant or self.tenant)._record_sync_capabilities(dict({'accepts_ai_policy': True}, **usage))

    def _enqueued(self):
        return patch.object(type(self.tenant), '_config_sync_enqueue', autospec=True)

    def test_it_is_sent_only_to_a_company_that_has_the_assistant_and_accepts_it(self):
        self.assertNotIn('nc_ai_policy', self.tenant._config_sync_vals())
        self._accept()
        self.assertEqual(self.tenant._config_sync_vals()['nc_ai_policy'], {'limit_usd': 5.0, 'external': True})
        self.tenant.module_override_ids.active = False
        self.assertNotIn('nc_ai_policy', self.tenant._config_sync_vals())
        self.assertFalse(self.tenant.nc_ai_entitled)

    def test_one_company_is_raised_and_the_others_keep_the_default(self):
        self._accept()
        self._accept(self.other)
        with self._enqueued() as enqueue:
            self.tenant.write({'nc_ai_own_limit': True, 'nc_ai_limit_usd': 40})
        self.assertEqual([call.args[0] for call in enqueue.call_args_list], [self.tenant], 'it reaches it at once')
        self.assertEqual(self.tenant._config_sync_vals()['nc_ai_policy']['limit_usd'], 40)
        self.assertEqual(self.other._config_sync_vals()['nc_ai_policy']['limit_usd'], 5)
        self.assertIn('5.00 USD per month -&gt; 40.00 USD per month', self.tenant.message_ids[0].body)
        self.tenant.nc_ai_limit_usd = 0
        self.assertEqual(self.tenant._config_sync_vals()['nc_ai_policy']['limit_usd'], 0, 'stopped, not the default')

    def test_the_default_reaches_every_company_without_its_own(self):
        self.tenant.write({'nc_ai_own_limit': True, 'nc_ai_limit_usd': 40})
        with self._enqueued() as enqueue:
            self.env['res.config.settings'].create({'nc_ai_default_limit_usd': 12.5}).execute()
        sent = self.Tenant.browse().union(*[call.args[0] for call in enqueue.call_args_list])
        self.assertIn(self.other, sent)
        self.assertNotIn(self.tenant, sent)
        self.assertEqual((self.tenant.nc_ai_effective_limit_usd, self.other.nc_ai_effective_limit_usd), (40, 12.5))
        for bad in (0, -1, 10001):
            with self.assertRaises(ValidationError):
                self.env['res.config.settings'].create({'nc_ai_default_limit_usd': bad})

    def test_a_limit_is_a_sane_figure(self):
        for bad in (-1, 10001):
            with self.assertRaises(ValidationError):
                self.tenant.write({'nc_ai_own_limit': True, 'nc_ai_limit_usd': bad})

    def test_the_figures_come_back_as_numbers_and_nothing_else(self):
        self._accept(ai_usage={'month': '2026-12', 'cost_usd': 4, 'requests': 9, 'question': 'secret'})
        self.assertEqual((self.tenant.nc_ai_month, self.tenant.nc_ai_used_usd, self.tenant.nc_ai_requests,
                          self.tenant.nc_ai_used_percent), ('2026-12', 4, 9, 80))
        self.assertTrue(self.tenant.nc_ai_read_at)
        for bad in ({'cost_usd': -1}, {'cost_usd': 'x', 'requests': True}, {'cost_usd': float('nan')}):
            self._accept(ai_usage=bad)
            self.assertEqual((self.tenant.nc_ai_used_usd, self.tenant.nc_ai_requests), (0, 0))

    def test_a_company_that_just_got_the_assistant_gets_its_allowance_at_once(self):
        pushed = []

        def push(tenant, db, vals):
            pushed.append('nc_ai_policy' in vals)
            tenant._record_sync_capabilities({'accepts_ai_policy': True})
            return True
        with patch.object(type(self.tenant), '_config_sync_push', autospec=True, side_effect=push):
            self.tenant.sync_workspace_config()
            self.assertEqual(pushed, [False, True])
            self.tenant.sync_workspace_config()
            self.assertEqual(pushed, [False, True, True], 'never a loop')
        self.tenant._config_sync_record('transient', error='boom')
        self.assertNotIn('nc_ai_policy', self.tenant._config_sync_vals(), 'the next push is the one known to work')

    def test_every_hour_only_the_companies_with_the_assistant(self):
        self.other.module_override_ids.active = False
        with self._enqueued() as enqueue:
            self.Tenant._cron_ai_usage()
        sent = self.Tenant.browse().union(*[call.args[0] for call in enqueue.call_args_list])
        self.assertIn(self.tenant, sent)
        self.assertNotIn(self.other, sent)

    def test_only_a_platform_administrator_decides(self):
        person = new_test_user(self.env, 'aiallowplain', groups='base.group_user')
        for vals in ({'nc_ai_own_limit': True}, {'nc_ai_limit_usd': 99}, {'nc_ai_own_limit': False}):
            with self.assertRaises(AccessError):
                self.tenant.with_user(person).write(vals)
        with self.assertRaises(AccessError):
            self.tenant.with_user(person).read(['nc_ai_used_usd'])
        with self.assertRaises(AccessError):
            self.tenant.with_user(person).action_nc_ai_read()
        # the settings page is open to a workspace's own administrator as well: not this figure
        owner = new_test_user(self.env, 'aiallowowner', groups='ncollection_core.group_role_owner')
        Settings = self.env['res.config.settings'].with_user(owner)
        with self.assertRaisesRegex(AccessError, 'platform administrator'):
            Settings.create({'nc_ai_default_limit_usd': 900}).set_values()
        self.assertEqual(self.Tenant._nc_ai_default_limit(), 5)
