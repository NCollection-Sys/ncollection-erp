# -*- coding: utf-8 -*-
"""REQ-007: a module installation never reports success it did not achieve, and never leaves a workspace locked.

The Al Andalus incident (2026-12-21): the runner's addons path lacked the payroll repository, `odoo -i` exited 0 with a
WARNING, the engine recorded "Installed", four modules stayed `to install`, and the release gate kept the workspace on
"This workspace is being updated" for hours. Every scenario here injects one failure and checks the observable end
state: the recorded state, the failed module, the diagnostic, what was (and was NOT) released, and the alert.

The tenant database is simulated by a fake subprocess that keeps a module table (states), so the engine's three
subprocesses (install, verify, release) see consistent behaviour. Real `odoo -i` against a real database is covered by
the provisioning suite.
"""
import contextlib
import io
import json
import re
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.ncollection_saas.models.provisioning_job import PROVISION_CHANNEL

SUBPROCESS = 'odoo.addons.ncollection_saas.models.saas_subprocess.SaasSubprocessMixin._run_odoo_subprocess'
PREFLIGHT = 'odoo.addons.ncollection_saas.models.module_install.TenantModuleInstall._nc_preflight_modules'


def _step_error(text):
    """What the subprocess mixin raises; ``text`` is a tool's output, not a sentence of ours to translate."""
    return UserError(text)


class FakeTenantDb:
    """A tenant module table plus a programmable `odoo -i`."""

    def __init__(self, install='ok', verify='ok', release='ok', start=None):
        self.states = dict(start or {})
        self.install, self.verify, self.release = install, verify, release
        self.calls = []

    def __call__(self, _self, cmd, label, stdin=None, env=None, timeout=None):
        if stdin and 'NC_STATES=' in stdin:
            self.calls.append('verify')
            if self.verify == 'crash':
                raise _step_error("could not connect to server")
            names = json.loads(re.search(r"'in', (\[[^\]]*\])", stdin).group(1).replace("'", '"'))
            if self.verify == 'garbage':
                return "Traceback ..."
            pending = {n: s for n, s in self.states.items() if s in ('to install', 'to upgrade', 'to remove')}
            return 'NC_STATES=' + json.dumps({'requested': {n: self.states.get(n, 'uninstalled') for n in names},
                                              'pending': pending})
        if stdin and 'NC_RELEASED=' in stdin:
            self.calls.append('release')
            if self.release == 'crash':
                raise _step_error("server closed the connection unexpectedly")
            released = sorted(n for n, s in self.states.items() if s == 'to install')
            for name in released:
                self.states[name] = 'uninstalled'
            pending = {n: s for n, s in self.states.items() if s in ('to install', 'to upgrade', 'to remove')}
            return 'NC_RELEASED=' + json.dumps({'released': released, 'pending': pending})
        self.calls.append('install')
        names = cmd[cmd.index('-i') + 1].split(',')
        if self.install == 'ok':
            for name in names:
                self.states[name] = 'installed'
            return 'Modules loaded.'
        if self.install == 'silent':        # exit 0, nothing installed: the Al Andalus case
            for name in names:
                self.states[name] = 'to install'
            return 'WARNING module payroll: not installable, skipped\nModules loaded.'
        if self.install == 'partial':       # one module installed, one dependency left behind
            self.states[names[0]] = 'installed'
            for name in names[1:]:
                self.states[name] = 'to install'
            return 'Modules loaded.'
        if self.install == 'nonzero':
            for name in names:
                self.states[name] = 'to install'
            raise _step_error("Step module install failed (exit 1): ImportError")
        if self.install == 'migration':     # died during a migration: an upgrade is half done
            self.states['base_extra'] = 'to upgrade'
            for name in names:
                self.states[name] = 'to install'
            raise _step_error("Step module install failed (exit -9): killed")
        if self.install == 'timeout':
            raise _step_error("Step module install failed: TimeoutExpired after 1800 seconds")
        raise AssertionError(self.install)


@tagged('post_install', '-at_install', 'req007')
class TestReq007InstallVerification(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.plan = cls.env['ncollection.subscription.plan'].create({
            'name': 'REQ007 Plan', 'code': 'REQ007PLAN', 'allowed_module_names': 'crm,calendar', 'max_users': 5})
        cls.tenant = cls.env['ncollection.tenant'].create({
            'company_name': 'REQ007 Co', 'database_name': 'reqseven', 'plan_id': cls.plan.id,
            'database_status': 'ready'})
        cls.other = cls.env['ncollection.tenant'].create({
            'company_name': 'REQ007 Other', 'database_name': 'reqsevenb', 'plan_id': cls.plan.id,
            'database_status': 'ready'})

    def _run(self, fake, tenant=None, preflight=None):
        patcher = patch(SUBPROCESS, new=lambda s, *a, **k: fake(s, *a, **k))
        patcher.start()
        self.addCleanup(patcher.stop)
        if preflight is not None:
            p2 = patch(PREFLIGHT, return_value=preflight)
            p2.start()
            self.addCleanup(p2.stop)
        sync = patch('odoo.addons.ncollection_saas.models.config_sync.TenantConfigSync._config_sync_enqueue')
        sync.start()
        self.addCleanup(sync.stop)
        tenant = tenant or self.tenant
        return tenant.run_module_install()

    def _alerts(self, tenant=None):
        return (tenant or self.tenant).message_ids.filtered(lambda m: 'Module installation' in (m.body or ''))

    # 1. addon path missing  /  2. folder without manifest  /  3. dependency unavailable
    def test_preflight_missing_addon_never_launches_the_install(self):
        fake = FakeTenantDb()
        ok = self._run(fake, preflight=['payroll: not found on the addons path (needed by ncollection_payroll) [/x]'])
        self.assertFalse(ok)
        self.assertEqual(self.tenant.module_install_state, 'failed')
        self.assertEqual(fake.calls, [], "nothing may touch the tenant when preflight fails")
        self.assertIn('payroll', self.tenant.module_install_failed_modules)
        self.assertIn('addons path', self.tenant.module_install_last_error)
        self.assertTrue(self._alerts())

    def test_real_preflight_finds_missing_modules_and_manifests(self):
        model = self.env['ncollection.tenant']
        self.assertEqual(model._nc_preflight_modules(['crm', 'calendar']), [])
        problems = model._nc_preflight_modules(['nc_req007_does_not_exist'])
        self.assertTrue(problems and problems[0].startswith('nc_req007_does_not_exist: not found'))
        with patch('odoo.modules.module.get_manifest', return_value={}):
            problems = model._nc_preflight_modules(['crm'])
        self.assertIn('no valid __manifest__.py', problems[0])

    def test_preflight_reports_the_dependency_chain(self):
        from odoo.modules import module as odoo_module
        real = odoo_module.get_module_path

        def fake_path(name, *args, **kwargs):
            return False if name == 'mail' else real(name, *args, **kwargs)
        with patch('odoo.modules.module.get_module_path', side_effect=fake_path):
            problems = self.env['ncollection.tenant']._nc_preflight_modules(['crm'])
        self.assertTrue(any(p.startswith('mail: not found') and 'needed by' in p for p in problems), problems)

    # 4. exit 0 without installing (Al Andalus)
    def test_exit_zero_without_install_is_failed_and_released(self):
        fake = FakeTenantDb(install='silent')
        self.assertFalse(self._run(fake))
        self.assertEqual(self.tenant.module_install_state, 'failed')
        self.assertNotEqual(self.tenant.module_install_state, 'done')
        self.assertFalse(self.tenant.module_install_last_ok)
        self.assertIn('database disagrees', self.tenant.module_install_last_error)
        self.assertEqual(fake.calls, ['install', 'verify', 'release'])
        self.assertEqual(fake.states, {'crm': 'uninstalled', 'calendar': 'uninstalled'},
                         "the 'to install' rows are cancelled so the gate opens for every other application")
        self.assertIn('Released', self.tenant.module_install_log)

    # 5. non-zero exit
    def test_nonzero_exit_is_failed_and_released(self):
        fake = FakeTenantDb(install='nonzero')
        self.assertFalse(self._run(fake))
        self.assertEqual(self.tenant.module_install_state, 'failed')
        self.assertNotIn('to install', fake.states.values())

    # 6. worker crash before installation / 7. crash during a migration
    def test_stale_job_becomes_recovery_required(self):
        self.tenant.write({'module_install_state': 'running', 'module_install_worker': 'runner pid 7'})
        self.env.cr.execute("UPDATE ncollection_tenant SET module_install_started = now() - interval '3 hours' "
                            "WHERE id = %s", [self.tenant.id])
        self.tenant.invalidate_recordset()
        self.assertEqual(self.env['ncollection.tenant']._nc_cron_detect_stale_installs(), 1)
        self.assertEqual(self.tenant.module_install_state, 'recovery_required')
        self.assertIn('runner pid 7', self.tenant.module_install_last_error)
        self.assertTrue(self._alerts())

    def test_a_dead_worker_leaves_queued_and_is_still_detected(self):
        """What a killed worker really leaves behind: its own states rolled back, the tenant on 'queued'."""
        Tenant = self.env['ncollection.tenant']
        self.tenant.module_install_state = 'queued'
        self.tenant.flush_recordset()
        self.env.cr.execute("UPDATE ncollection_tenant SET write_date = now() at time zone 'utc' - interval '3 hours'"
                            " WHERE id = %s", [self.tenant.id])
        self.tenant.invalidate_recordset()
        fake = FakeTenantDb(start={'payroll': 'to install'})
        with patch(SUBPROCESS, lambda s, cmd, label, **kw: fake(s, cmd, label, **kw)):
            self.assertEqual(Tenant._nc_cron_detect_stale_installs(), 1, 'no live job: abandoned')
        self.assertEqual(self.tenant.module_install_state, 'failed')
        self.assertNotIn('to install', fake.states.values(), 'the workspace is not left behind the update gate')
        self.assertTrue(self._alerts())

    def test_a_waiting_job_is_not_abandoned(self):
        self.tenant.module_install_state = 'queued'
        self.tenant.with_delay(identity_key='nc-module-install-%s' % self.tenant.id).run_module_install()
        self.tenant.flush_recordset()
        self.env.cr.execute("UPDATE ncollection_tenant SET write_date = now() at time zone 'utc' - interval '3 hours'"
                            " WHERE id = %s", [self.tenant.id])
        self.tenant.invalidate_recordset()
        self.assertEqual(self.env['ncollection.tenant']._nc_cron_detect_stale_installs(), 0)
        self.assertEqual(self.tenant.module_install_state, 'queued')

    def test_fresh_running_job_is_not_touched(self):
        self.tenant.write({'module_install_state': 'running', 'module_install_started': '2999-01-01 00:00:00'})
        self.assertEqual(self.env['ncollection.tenant']._nc_cron_detect_stale_installs(), 0)
        self.assertEqual(self.tenant.module_install_state, 'running')

    def test_crash_during_migration_keeps_the_gate_and_never_touches_upgrades(self):
        fake = FakeTenantDb(install='migration')
        self.assertFalse(self._run(fake))
        self.assertEqual(self.tenant.module_install_state, 'recovery_required')
        self.assertEqual(fake.states['base_extra'], 'to upgrade', "a half-done upgrade is never cancelled")
        self.assertIn('base_extra=to upgrade', self.tenant.module_install_last_error + self.tenant.module_install_log)

    # 8. database connection lost
    def test_lost_connection_during_verification_is_recovery_required(self):
        fake = FakeTenantDb(verify='crash')
        self.assertFalse(self._run(fake))
        self.assertEqual(self.tenant.module_install_state, 'recovery_required')
        self.assertNotIn('release', fake.calls, "nothing is changed on a database we cannot read")

    def test_lost_connection_during_release_is_recovery_required(self):
        fake = FakeTenantDb(install='silent', release='crash')
        self.assertFalse(self._run(fake))
        self.assertEqual(self.tenant.module_install_state, 'recovery_required')

    def test_unreadable_verification_output_is_not_success(self):
        self.assertFalse(self._run(FakeTenantDb(verify='garbage')))
        self.assertEqual(self.tenant.module_install_state, 'recovery_required')

    # 9. timeout
    def test_timeout_is_failed_with_reason(self):
        self.assertFalse(self._run(FakeTenantDb(install='timeout')))
        self.assertEqual(self.tenant.module_install_state, 'failed')
        self.assertIn('Timeout', self.tenant.module_install_last_error)

    # 10. duplicate activation requests
    def test_duplicate_requests_share_one_job(self):
        self.tenant.action_install_licensed_modules()
        self.tenant.action_install_licensed_modules()
        jobs = self.env['queue.job'].search([('identity_key', '=', 'nc-module-install-%s' % self.tenant.id),
                                             ('state', 'in', ('pending', 'enqueued'))])
        self.assertEqual(len(jobs), 1)

    def test_retry_is_refused_while_running(self):
        self.tenant.module_install_state = 'running'
        with self.assertRaises(UserError):
            self.tenant.action_retry_module_install()

    # 11. concurrent entitlement changes
    def test_entitlement_changes_while_a_job_waits_are_all_installed_once(self):
        """The job reads what the tenant is licensed for when it RUNS, so changes made while it waits are in it."""
        self.tenant._nc_enqueue_module_install()
        self.plan.allowed_module_names = 'crm,calendar,project'
        self.tenant.module_override_ids = [(0, 0, {'module_name': 'fleet', 'mode': 'enable'})]
        jobs = self.env['queue.job'].search([('identity_key', '=', 'nc-module-install-%s' % self.tenant.id),
                                             ('state', 'in', ('pending', 'enqueued'))])
        self.assertEqual(len(jobs), 1)
        fake = FakeTenantDb()
        self.assertTrue(self._run(fake))
        self.assertEqual(fake.states, dict.fromkeys(
            ('crm', 'calendar', 'project', 'ncollection_project', 'fleet'), 'installed'))

    # 12. deactivation and reactivation
    def test_deactivate_then_reactivate_a_module(self):
        """Deactivating removes the licence, never the module or its data; reactivating is verified like an install."""
        fake = FakeTenantDb()
        self._run(fake)
        override = self.env['ncollection.tenant.module.override'].create({
            'tenant_id': self.tenant.id, 'module_name': 'crm', 'mode': 'disable'})
        self.assertNotIn('crm', self.tenant._nc_licensed_module_list())
        self.assertTrue(self.tenant.run_module_install())
        self.assertEqual(fake.states['crm'], 'installed', 'nothing is uninstalled')
        override.unlink()
        self.assertIn('crm', self.tenant._nc_licensed_module_list())
        self.assertTrue(self.tenant.run_module_install())
        self.assertEqual((self.tenant.module_install_state, fake.states['crm']), ('done', 'installed'))

    # 13. partially installed dependency graph
    def test_partial_graph_is_failed_naming_the_missing_module(self):
        fake = FakeTenantDb(install='partial')
        self.assertFalse(self._run(fake))
        self.assertEqual(self.tenant.module_install_state, 'failed')
        self.assertTrue(self.tenant.module_install_failed_modules)
        self.assertNotIn('to install', fake.states.values())

    # 14. failed job, then a safe retry
    def test_failed_then_retry_succeeds_and_is_verified(self):
        fake = FakeTenantDb(install='silent')
        self._run(fake)
        self.assertEqual(self.tenant.module_install_state, 'failed')
        fake.install = 'ok'
        self.assertTrue(self.tenant.run_module_install())
        self.assertEqual(self.tenant.module_install_state, 'done')
        self.assertFalse(self.tenant.module_install_failed_modules)
        self.assertEqual(fake.states, {'crm': 'installed', 'calendar': 'installed'})

    # 15. gate recovery: success needs NO pending operation anywhere
    def test_success_requires_no_pending_operation_anywhere(self):
        fake = FakeTenantDb(start={'sale': 'to upgrade'})
        self.assertFalse(self._run(fake))
        self.assertNotEqual(self.tenant.module_install_state, 'done')
        self.assertEqual(fake.states['sale'], 'to upgrade')

    # 18. multi-tenant isolation
    def test_one_tenants_failure_does_not_touch_another(self):
        bad, good = FakeTenantDb(install='silent'), FakeTenantDb()
        self._run(bad)
        with patch(SUBPROCESS, new=lambda s, *a, **k: good(s, *a, **k)):
            self.other.run_module_install()
        self.assertEqual(self.tenant.module_install_state, 'failed')
        self.assertEqual(self.other.module_install_state, 'done')
        self.assertFalse(self._alerts(self.other))

    def test_happy_path_records_worker_and_verification(self):
        fake = FakeTenantDb()
        self.assertTrue(self._run(fake))
        self.assertEqual(self.tenant.module_install_state, 'done')
        self.assertEqual(fake.calls, ['install', 'verify'])
        self.assertIn('pid', self.tenant.module_install_worker)
        self.assertTrue(self.tenant.module_install_started)

    # alerts: one open to-do per incident, closed by the verified recovery
    def test_failure_opens_one_todo_and_recovery_closes_it(self):
        fake = FakeTenantDb(install='silent')
        self._run(fake)
        todo = self.tenant.module_install_activity_id
        self.assertTrue(todo)
        self.tenant.run_module_install()
        self.assertEqual(self.tenant.module_install_activity_id, todo, "a repeated failure is the same incident")
        fake.install = 'ok'
        self.tenant.run_module_install()
        self.assertFalse(self.tenant.module_install_activity_id)

    def test_discovery_check_alerts_before_an_installation_needs_the_module(self):
        model = self.env['ncollection.tenant']
        licensed = self.tenant._nc_licensed_module_list()

        def missing(_self, modules):
            return ['crm: not found on the addons path [/x]'] if modules == licensed else []
        states = (self.tenant + self.other).mapped('module_install_state')
        with patch(PREFLIGHT, new=missing):
            self.assertTrue(model.nc_check_module_discovery())
            todo = self.tenant.module_discovery_activity_id
            self.assertTrue(todo)
            self.assertIn('crm: not found', self.tenant.module_discovery_error)
            model.nc_check_module_discovery()
            self.assertEqual(self.tenant.module_discovery_activity_id, todo, "no second to-do for the same incident")
        self.assertEqual((self.tenant + self.other).mapped('module_install_state'), states, "a check installs nothing")
        with patch(PREFLIGHT, return_value=[]):
            self.assertEqual(model.nc_check_module_discovery(), 0)
        self.assertFalse(self.tenant.module_discovery_error)
        self.assertFalse(self.tenant.module_discovery_activity_id)

    def test_discovery_check_runs_on_the_runner_channel(self):
        self.env['ncollection.tenant']._nc_cron_check_module_discovery()
        job = self.env['queue.job'].search([('identity_key', '=', 'nc-module-discovery')])
        self.assertEqual(len(job), 1)
        self.assertEqual(job.channel, PROVISION_CHANNEL)

    def test_release_script_runs_on_the_real_module_model(self):
        """The fake above cannot see a method Odoo does not have: the runner proof of 2026-12-23 failed on one."""
        Module = self.env['ir.module.module']
        waiting, upgrading = Module.create([
            {'name': 'nc_req007_waiting', 'state': 'to install'},
            {'name': 'nc_req007_upgrading', 'state': 'to upgrade'}])
        out, script = io.StringIO(), self.env['ncollection.tenant']._nc_release_script()
        with patch.object(self.env.cr, 'commit', lambda: None), contextlib.redirect_stdout(out):
            exec(script, {'env': self.env})  # noqa: S102 # pylint: disable=exec-used
        data = json.loads(out.getvalue().strip().splitlines()[-1][len('NC_RELEASED='):])
        self.assertIn(waiting.name, data['released'])
        self.assertEqual(waiting.state, 'uninstalled')
        self.assertEqual(upgrading.state, 'to upgrade', "a possible half migration is never touched")
        self.assertEqual(data['pending'].get(upgrading.name), 'to upgrade')
