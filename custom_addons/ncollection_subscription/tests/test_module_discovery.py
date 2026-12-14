# -*- coding: utf-8 -*-
"""Owner addendum: every future module reaches the plan / tenant catalog from its own manifest, with no code naming it;
the offer is controlled (opt-in, installable, not replaced); discovery is audited and idempotent."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

META = 'odoo.addons.ncollection_subscription.models.subscription_plan.nc_catalog_meta'


@tagged('post_install', '-at_install', 'nc_module_discovery')
class TestModuleDiscovery(TransactionCase):

    def setUp(self):
        super().setUp()
        self.Plan = self.env['ncollection.subscription.plan']
        self.Module = self.env['ir.module.module'].sudo()

    def _offered(self):
        return {e['name'] for e in self.Plan.get_selectable_modules()['optional']}

    def _new_module(self, name, **vals):
        """A module as Odoo records it once it is on the addons path (what update_list writes)."""
        return self.Module.create(dict({'name': name, 'shortdesc': name, 'state': 'uninstalled'}, **vals))

    def test_01_a_brand_new_application_is_offered_without_any_code_naming_it(self):
        self._new_module('nc_probe_future_app', application=True)
        self.assertIn('nc_probe_future_app', self._offered())

    def test_02_a_technical_module_is_not_offered_unless_its_manifest_opts_in(self):
        self._new_module('nc_probe_technical', application=False)
        self.assertNotIn('nc_probe_technical', self._offered())
        with patch(META, side_effect=lambda n: {'offer': True} if n == 'nc_probe_technical' else {}):
            self.assertIn('nc_probe_technical', self._offered())

    def test_03_an_application_can_opt_out(self):
        self._new_module('nc_probe_hidden_app', application=True)
        with patch(META, side_effect=lambda n: {'offer': False} if n == 'nc_probe_hidden_app' else {}):
            self.assertNotIn('nc_probe_hidden_app', self._offered())

    def test_04_a_module_with_a_missing_dependency_is_never_offered(self):
        probe = self._new_module('nc_probe_broken_app', application=True)
        self.env['ir.module.module.dependency'].sudo().create({'module_id': probe.id, 'name': 'nc_not_on_disk'})
        self.assertNotIn('nc_probe_broken_app', self._offered())

    def test_05_an_app_that_wraps_an_engine_replaces_it_in_the_catalog(self):
        self._new_module('nc_probe_engine', application=True)
        self._new_module('nc_probe_wrapper', application=True)
        self.assertIn('nc_probe_engine', self._offered())
        with patch(META, side_effect=lambda n: {'offer': True, 'replaces': ['nc_probe_engine']}
                   if n == 'nc_probe_wrapper' else {}):
            offered = self._offered()
        self.assertIn('nc_probe_wrapper', offered)
        self.assertNotIn('nc_probe_engine', offered)

    def test_06_payroll_is_offered_as_one_application_not_the_bare_engine(self):
        self.assertTrue(self.Module.search_count([('name', '=', 'ncollection_payroll'),
                                                  ('state', '!=', 'uninstallable')]),
                        'ncollection_payroll must be on the addons path (CI aggregates OCA payroll)')
        offered = self._offered()
        self.assertIn('ncollection_payroll', offered)
        self.assertNotIn('payroll', offered, "OCA's engine installs as Payroll's dependency; it is not sold alone")
        label = next(e['label'] for e in self.Plan.get_selectable_modules()['optional']
                     if e['name'] == 'ncollection_payroll')
        self.assertEqual(label, 'Payroll')

    def test_07_discovery_is_audited_and_idempotent(self):
        Discovery = self.env['ncollection.module.discovery']
        manual = Discovery._nc_run('manual')
        self.assertTrue(manual, 'a manual run always leaves a line')
        self.assertFalse(Discovery._nc_run('cron'), 'a scheduled run with nothing new records nothing')
        # a module that appears between two runs is reported as added and newly offered
        with patch.object(type(self.Module), 'update_list',
                          lambda m: self._new_module('nc_probe_deployed', application=True) and [0, 1]):
            run = Discovery._nc_run('cron')
        self.assertIn('nc_probe_deployed', run.added)
        self.assertIn('nc_probe_deployed', run.newly_offered)

    def test_08_only_a_system_administrator_can_run_discovery(self):
        from odoo.exceptions import AccessError
        user = self.env['res.users'].create({'name': 'Disc Probe', 'login': 'nc_disc_probe',
                                             'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        with self.assertRaises(AccessError):
            self.env['ncollection.module.discovery'].with_user(user).action_nc_discover_now()

    def test_09_an_uninstallable_wrapper_does_not_hide_the_engine(self):
        self._new_module('nc_probe_engine2', application=True)
        wrapper = self._new_module('nc_probe_wrapper2', application=True)
        self.env['ir.module.module.dependency'].sudo().create({'module_id': wrapper.id, 'name': 'nc_not_on_disk'})
        with patch(META, side_effect=lambda n: {'offer': True, 'replaces': ['nc_probe_engine2']}
                   if n == 'nc_probe_wrapper2' else {}):
            offered = self._offered()
        self.assertNotIn('nc_probe_wrapper2', offered)
        self.assertIn('nc_probe_engine2', offered)
