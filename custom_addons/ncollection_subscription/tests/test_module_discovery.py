# -*- coding: utf-8 -*-
"""Owner addendum: every future module reaches the plan / tenant catalog from its own manifest, with no code naming it;
the offer is controlled (opt-in, installable, not replaced); discovery is audited and idempotent."""
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

META = 'odoo.addons.ncollection_subscription.models.subscription_plan.nc_catalog_meta'
ELIG_META = 'odoo.addons.ncollection_subscription.models.tenant_eligibility.nc_catalog_meta'
FP = 'odoo.addons.ncollection_subscription.models.module_discovery.addons_fingerprint'
DISK = 'odoo.addons.ncollection_subscription.models.subscription_plan.nc_module_path'
# a test that makes the scan fail EXPECTS the logged traceback; unclaimed, it fails the suite's traceback grep
LOG = 'odoo.addons.ncollection_subscription.models.module_discovery'


@tagged('post_install', '-at_install', 'nc_module_discovery')
class TestModuleDiscovery(TransactionCase):

    def setUp(self):
        super().setUp()
        # probe rows have no folder on disk: treat them as deployed, everything else as it really is
        from odoo.addons.ncollection_subscription.models import module_discovery as md
        real = md.nc_module_path
        patcher = patch(DISK, side_effect=lambda n: '/probe/' + n if n.startswith('nc_probe') else real(n))
        patcher.start()
        self.addCleanup(patcher.stop)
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
        wrapper = self._new_module('nc_probe_wrapper', application=True)
        self.env['ir.module.module.dependency'].sudo().create({'module_id': wrapper.id, 'name': 'nc_probe_engine'})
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
                          lambda m: self._new_module('nc_probe_deployed', application=True) and [0, 1]), \
                patch(FP, return_value='a-new-deployment'):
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

    # ---- A. 'replaces' can hide only an engine the app depends on -------------------------------------------------
    def test_10_replaces_cannot_hide_an_unrelated_module(self):
        self._new_module('nc_probe_victim', application=True)
        self._new_module('nc_probe_hider', application=True)
        with patch(META, side_effect=lambda n: {'offer': True, 'replaces': ['nc_probe_victim']}
                   if n == 'nc_probe_hider' else {}):
            offered = self._offered()
        self.assertIn('nc_probe_victim', offered, 'a manifest must never hide a module it does not depend on')
        self.assertIn('nc_probe_hider', offered)

    def test_11_replaces_works_through_a_transitive_dependency(self):
        engine = self._new_module('nc_probe_engine3', application=True)
        middle = self._new_module('nc_probe_middle3')
        wrapper = self._new_module('nc_probe_wrapper3', application=True)
        Dep = self.env['ir.module.module.dependency'].sudo()
        Dep.create({'module_id': middle.id, 'name': engine.name})
        Dep.create({'module_id': wrapper.id, 'name': middle.name})
        with patch(META, side_effect=lambda n: {'offer': True, 'replaces': ['nc_probe_engine3']}
                   if n == 'nc_probe_wrapper3' else {}):
            offered = self._offered()
        self.assertNotIn('nc_probe_engine3', offered)
        self.assertIn('nc_probe_wrapper3', offered)

    # ---- B. country-specific modules follow the tenant's country ---------------------------------------------------
    def _tenant(self, code):
        plan = self.env['ncollection.subscription.plan'].create({
            'name': 'Country plan ' + code, 'code': 'NCCTRY' + code, 'allowed_module_names': 'nc_probe_statutory',
            'max_users': 3})
        if not self.Module.search_count([('name', '=', 'nc_probe_statutory')]):
            self._new_module('nc_probe_statutory')
        return self.env['ncollection.tenant'].create({
            'company_name': 'Country Co ' + code, 'database_name': 'ncctry' + code.lower(),
            'email': 'o@ctry%s.example' % code.lower(), 'plan_id': plan.id,
            'country_id': self.env.ref('base.' + code.lower()).id})

    def test_12_a_statutory_module_reaches_only_tenants_of_its_country(self):
        meta = (lambda n: {'offer': True, 'countries': ['AE']} if n == 'nc_probe_statutory' else {})
        ae, eg = self._tenant('AE'), self._tenant('EG')
        with patch(ELIG_META, side_effect=meta):
            self.assertIn('nc_probe_statutory', ae._nc_effective_module_list())
            self.assertNotIn('nc_probe_statutory', eg._nc_effective_module_list(),
                             'a plan must never entitle an Egyptian tenant to UAE statutory rules')

    def test_13_an_override_for_the_wrong_country_is_refused(self):
        from odoo.exceptions import ValidationError
        meta = (lambda n: {'offer': True, 'countries': ['AE']} if n == 'nc_probe_statutory' else {})
        eg = self._tenant('EG')
        with patch(ELIG_META, side_effect=meta), self.assertRaises(ValidationError):
            self.env['ncollection.tenant.module.override'].create(
                {'tenant_id': eg.id, 'module_name': 'nc_probe_statutory', 'mode': 'enable', 'reason': 'test'})

    def test_14_the_shipped_payroll_localizations_declare_their_country(self):
        from odoo.addons.ncollection_subscription.models.tenant_eligibility import nc_module_countries
        self.assertEqual(nc_module_countries('ncollection_payroll_uae'), {'AE'})
        self.assertEqual(nc_module_countries('ncollection_payroll_egypt'), {'EG'})

    # ---- C. one discovery at a time, never during an install / upgrade --------------------------------------------
    def test_15_a_second_concurrent_discovery_is_skipped_not_doubled(self):
        from odoo.exceptions import UserError
        from odoo.addons.ncollection_subscription.models.module_discovery import DISCOVERY_LOCK
        Discovery = self.env['ncollection.module.discovery']
        from odoo.sql_db import db_connect
        with db_connect(self.env.cr.dbname).cursor() as other:
            other.execute('SELECT pg_advisory_lock(%s)', [DISCOVERY_LOCK])
            try:
                self.assertFalse(Discovery._nc_run('cron'))
                with self.assertRaises(UserError):
                    Discovery._nc_run('manual')
            finally:
                other.execute('SELECT pg_advisory_unlock(%s)', [DISCOVERY_LOCK])
        self.assertTrue(Discovery._nc_run('manual'), 'it runs again once the other one is done')

    def test_16_discovery_waits_for_a_pending_install_or_upgrade(self):
        probe = self._new_module('nc_probe_pending')
        probe.state = 'to upgrade'
        with patch.object(type(self.Module), 'update_list') as scan:
            self.assertFalse(self.env['ncollection.module.discovery']._nc_run('cron'))
        scan.assert_not_called()

    def test_17_a_failed_scan_is_recorded_and_the_next_run_recovers(self):
        Discovery = self.env['ncollection.module.discovery']

        def boom(_):
            raise RuntimeError('lock timeout')
        with patch.object(type(self.Module), 'update_list', boom), patch(FP, return_value='fp-1'), \
                self.assertLogs(LOG, 'ERROR'):
            failed = Discovery._nc_run('cron')
        self.assertIn('lock timeout', failed.error)
        with patch(FP, return_value='fp-1'):
            again = Discovery._nc_run('manual')
        self.assertFalse(again.error, 'a failed scan did not record its fingerprint, so the next run scans again')

    # ---- D. no registry work when nothing was deployed; never stale after a deployment ----------------------------
    def test_18_the_scheduled_scan_runs_only_when_something_was_deployed(self):
        Discovery = self.env['ncollection.module.discovery']
        with patch(FP, return_value='fp-A'):
            Discovery._nc_run('manual')
            with patch.object(type(self.Module), 'update_list') as scan:
                Discovery._nc_run('cron')
            scan.assert_not_called()
        with patch(FP, return_value='fp-B'), patch.object(type(self.Module), 'update_list') as scan:
            Discovery._nc_run('cron')
        scan.assert_called_once()

    def test_19_the_fingerprint_changes_when_a_manifest_changes(self):
        import os
        import tempfile
        from odoo.tools import config
        from odoo.addons.ncollection_subscription.models import module_discovery as md
        with tempfile.TemporaryDirectory() as root:
            mod = os.path.join(root, 'nc_fp_probe')
            os.mkdir(mod)
            manifest = os.path.join(mod, '__manifest__.py')
            with open(manifest, 'w') as fh:
                fh.write("{'name': 'a'}")
            with patch.dict(config.options, {'addons_path': root}):
                first = md.addons_fingerprint()
                with open(manifest, 'w') as fh:
                    fh.write("{'name': 'a changed manifest'}")
                self.assertNotEqual(first, md.addons_fingerprint())

    def test_20_a_module_whose_folder_is_gone_is_no_longer_offered(self):
        self._new_module('nc_gone_app', application=True)          # a row Odoo kept, no folder deployed
        self.assertNotIn('nc_gone_app', self._offered())

    def test_21_a_module_removed_from_disk_is_reported_by_the_next_run(self):
        Discovery = self.env['ncollection.module.discovery']
        self._new_module('nc_probe_retired', application=True)
        first = Discovery._nc_run('manual')
        self.assertIn('nc_probe_retired', first.offered)
        from odoo.addons.ncollection_subscription.models import module_discovery as md
        real = md.nc_module_path
        gone = (lambda n: None if n == 'nc_probe_retired'
                else ('/probe/' + n if n.startswith('nc_probe') else real(n)))
        with patch(DISK, side_effect=gone), patch.object(md, 'nc_module_path', side_effect=gone):
            run = Discovery._nc_run('manual')
        self.assertIn('nc_probe_retired', run.removed or '')
        self.assertNotIn('nc_probe_retired', run.offered)

    def test_22_a_tenant_with_no_country_never_gets_a_statutory_module(self):
        """Fail-closed (directive: no accidental statutory rules), and logged so an operator can see why."""
        meta = (lambda n: {'offer': True, 'countries': ['AE']} if n == 'nc_probe_statutory' else {})
        tenant = self._tenant('AE')
        tenant.country_id = False
        with patch(ELIG_META, side_effect=meta), self.assertLogs(
                'odoo.addons.ncollection_subscription.models.tenant_eligibility', level='WARNING') as logs:
            self.assertNotIn('nc_probe_statutory', tenant._nc_effective_module_list())
        self.assertIn('not set', '\n'.join(logs.output))

    def test_23_a_manifest_edit_counts_without_a_restart(self):
        import os
        import tempfile
        import odoo.addons
        from odoo.addons.ncollection_subscription.models import module_discovery as md
        with tempfile.TemporaryDirectory() as root:
            mod = os.path.join(root, 'nc_meta_probe')
            os.mkdir(mod)
            manifest = os.path.join(mod, '__manifest__.py')
            with open(manifest, 'w') as fh:
                fh.write("{'name': 'p', 'nc_catalog': {'countries': ['AE']}}")
            with patch.object(odoo.addons, '__path__', [root]):
                self.assertEqual(md.nc_catalog_meta('nc_meta_probe').get('countries'), ['AE'])
                with open(manifest, 'w') as fh:
                    fh.write("{'name': 'p', 'nc_catalog': {'countries': ['EG', 'SA']}}")
                os.utime(manifest, ns=(1, 10 ** 18))          # a different mtime, as a deployment gives it
                self.assertEqual(md.nc_catalog_meta('nc_meta_probe').get('countries'), ['EG', 'SA'])

    def test_24_the_same_failure_is_recorded_once_not_every_hour(self):
        Discovery = self.env['ncollection.module.discovery']

        def boom(_):
            raise RuntimeError('lock timeout')
        with patch.object(type(self.Module), 'update_list', boom), patch(FP, return_value='fp-x'), \
                self.assertLogs(LOG, 'ERROR'):
            first = Discovery._nc_run('cron')
            second = Discovery._nc_run('cron')
        self.assertTrue(first.error)
        self.assertFalse(second, 'an identical failure does not add a second line')

    def test_25_the_scan_timeout_does_not_outlive_the_scan(self):
        self.env.cr.execute('SHOW lock_timeout')
        before = self.env.cr.fetchone()[0]
        self.env['ncollection.module.discovery']._nc_run('manual')
        self.env.cr.execute('SHOW lock_timeout')
        self.assertEqual(self.env.cr.fetchone()[0], before)
