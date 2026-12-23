# -*- coding: utf-8 -*-
"""Install a plan's newly licensed modules into an EXISTING tenant DB (#459).

THE GAP THIS CLOSES. Provisioning installs `CORE_TENANT_MODULES` + the plan's
modules when a tenant database is created. After that, a plan change only ever
pushed *licensing* — config sync writes `allowed_module_names` into the tenant's
`ncollection.workspace.config`, which drives Ring 1 (menus) and Ring 2 (ORM).
Nothing installed the module, so a tenant could be shown an application that did
not exist in their database. The launcher made that visible; the defect was
older than the launcher.

SHAPE, AND WHY THIS ONE. The install runs the same way provisioning and fleet
migration run tenant-side work: an ISOLATED `odoo` SUBPROCESS driven from the
platform (`SaasSubprocessMixin`), never an ORM cursor on the tenant database
(Rule 3 / two-layer), and never from a web request. The module set comes from
the tenant's plan — a caller cannot name modules — so the worst a compromised
caller achieves is installing what the tenant is already licensed for.

`odoo -i` IS IDEMPOTENT for already-installed modules, which is what makes this
safe to re-run: the engine does not need to read the tenant's module table to
decide what is missing, so there is no cross-database read and no stale
"missing" list to get wrong.

NOT UNINSTALLING, DELIBERATELY. Revoking a licence hides the app (Ring 1) and
blocks its models (Ring 2); it does NOT uninstall. Uninstalling drops the
module's tables — customer data — and Odoo offers no supported way to put it
back. Losing data because a subscription was downgraded for a month is a
different and much worse failure than an app that stops being reachable. If the
product ever wants physical removal it needs its own ticket, with a backup step
and an explicit confirmation; it is not a side effect of a plan edit.
"""
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from .provisioning_job import CORE_TENANT_MODULES, PROVISION_CHANNEL

_logger = logging.getLogger(__name__)

MODULE_INSTALL_STATES = [
    ('none', 'Nothing to do'),
    ('queued', 'Pending'),
    ('preflight', 'Preflight'),
    ('running', 'Installing'),
    ('verifying', 'Verifying'),
    ('done', 'Completed (verified)'),
    ('failed', 'Failed'),
    ('recovery_required', 'Recovery Required'),
]


class TenantModuleInstall(models.Model):
    # The tenant gains the platform's subprocess primitives here — the same
    # mixin provisioning_job and fleet_migration_line use, so the isolated
    # `odoo` invocation, the connection args and the DB-name guard have ONE
    # definition (#243's lesson).
    #
    # With a LIST _inherit, _name must be set explicitly — no exception.
    _name = 'ncollection.tenant'
    _inherit = ['ncollection.tenant', 'ncollection.saas.subprocess.mixin']

    module_install_state = fields.Selection(
        MODULE_INSTALL_STATES, default='none', readonly=True, copy=False,
        string='Module Installation',
        help="Result of the last attempt to install this tenant's licensed "
             "modules into its database. 'Failed' means the modules are "
             "licensed but NOT usable yet — the workspace is not ready.")
    module_install_last_ok = fields.Datetime(
        readonly=True, copy=False, string='Modules Installed On')
    module_install_last_error = fields.Char(readonly=True, copy=False)
    module_install_log = fields.Text(readonly=True, copy=False)
    # REQ-007: what an administrator needs to act on a failure without touching the database
    module_install_failed_modules = fields.Char(readonly=True, copy=False, string='Failed Modules')
    module_install_started = fields.Datetime(readonly=True, copy=False, string='Installation Started')
    module_install_worker = fields.Char(readonly=True, copy=False, string='Executed By Worker')
    # the open to-do of a failed installation / of modules the runner cannot find: one per incident, closed on recovery
    module_install_activity_id = fields.Many2one('mail.activity', readonly=True, copy=False, ondelete='set null')
    module_discovery_error = fields.Char(readonly=True, copy=False, string='Undiscoverable Modules')
    module_discovery_activity_id = fields.Many2one('mail.activity', readonly=True, copy=False, ondelete='set null')

    # ---- the admin entry point -------------------------------------------
    def action_install_licensed_modules(self):
        """Queue the install of this tenant's plan modules into its database.

        Refuses a tenant with no ready database rather than queueing work that
        cannot succeed — the same stance `action_config_sync_now` takes.
        """
        for tenant in self:
            if tenant.database_status != 'ready' or not tenant.database_name:
                raise UserError(self.env._(
                    "Tenant '%s' has no ready database to install into.",
                    tenant.company_name))
            modules = tenant._nc_licensed_module_list()
            if not modules:
                raise UserError(self.env._(
                    "Plan '%s' licenses no additional modules — the core "
                    "modules are already installed.",
                    tenant.plan_id.name or '—'))
            tenant.write({
                'module_install_state': 'queued',
                'module_install_last_error': False,
            })
            tenant.with_delay(
                channel=PROVISION_CHANNEL,
                description=self.env._(
                    "Install licensed modules for '%s'", tenant.database_name),
                identity_key='nc-module-install-%s' % tenant.id,
            ).run_module_install()
        return True

    def action_install_licensed_modules_sync(self):
        """Run it inline (manual button / tests). Same engine, no queue —
        mirroring provisioning's `action_run_sync`, and the path that works on
        a stack without the queue_job runner."""
        for tenant in self:
            tenant.run_module_install()
        return True

    # ---- the engine -------------------------------------------------------
    def run_module_install(self):
        """Install the plan's modules into the tenant DB. Public so queue_job
        can call it in the runner worker.

        REQ-007 (Al Andalus, 2026-12-21): `odoo -i` exits 0 when a module is not on its addons path (a WARNING, then
        "Modules loaded."); this engine recorded "Installed" while four modules sat in ``to install`` and the release
        gate held the workspace behind "This workspace is being updated" for hours. So success is never taken from the
        exit code:

        1. PREFLIGHT, in THIS process (the subprocess uses the same rcfile, so the same addons path): every requested
           module and every dependency must be discoverable and installable. A miss fails BEFORE anything touches the
           tenant, naming the module, the dependency chain and the addons path searched.
        2. INSTALL (`odoo -i`, isolated subprocess, as before).
        3. VERIFY (isolated `odoo shell`, read-only): every requested module ``installed`` and NOTHING left in
           ``to install`` / ``to upgrade`` / ``to remove``. Anything else is FAILED with the exact states.
        4. RELEASE (only on failure): rows left in ``to install`` by a failed attempt are set back to
           ``uninstalled`` (Odoo 19 has no per-module cancel, and its ``button_reset_state`` also clears pending
           upgrades and removals, so it is not used). A ``to install`` module has no
           tables yet, so this changes no schema and loses no data; it is what lets the release gate open again for every other application. ``to upgrade`` /
           ``to remove`` are NEVER touched: those mean a migration may be half done, the gate must stay, and the tenant
           is marked RECOVERY REQUIRED.

        Failure is RECORDED, not raised: the caller's transaction must commit the failed state.
        """
        self.ensure_one()
        db = self.database_name
        modules = self._nc_licensed_module_list()
        if not modules:
            self.write({'module_install_state': 'none'})
            return True
        self._assert_safe_db_name(db)
        self.write({
            'module_install_state': 'preflight',
            'module_install_started': fields.Datetime.now(),
            'module_install_worker': self._nc_worker_identity(),
            'module_install_failed_modules': False,
        })
        problems = self._nc_preflight_modules(modules)
        if problems:
            return self._nc_install_failed(
                'failed', self.env._("Preflight failed, nothing was installed: %s", '; '.join(problems)),
                failed=sorted({p.split(':', 1)[0] for p in problems}))
        self.write({'module_install_state': 'running'})
        try:
            cmd = ['odoo'] + self._odoo_conn_args(db) + [
                '-i', ','.join(modules),
                '--stop-after-init', '--no-http', '--max-cron-threads=0',
            ]
            out = self._run_odoo_subprocess(cmd, self.env._("module install"))
        except Exception as exc:  # noqa: BLE001 - must record, not propagate
            return self._nc_install_failed('failed', str(exc), log=str(exc), release=True)

        self.write({'module_install_state': 'verifying'})
        states = self._nc_module_states(db, modules)
        if states is None:
            return self._nc_install_failed(
                'recovery_required',
                self.env._("The install ran but its result could not be read back; the workspace was left as it is."),
                log=out)
        not_installed = sorted(m for m in modules if states['requested'].get(m) != 'installed')
        pending = states['pending']
        if not_installed or pending:
            detail = self.env._(
                "Odoo reported success but the database disagrees. Not installed: %(missing)s. Pending operations: "
                "%(pending)s.",
                missing=', '.join('%s (%s)' % (m, states['requested'].get(m, 'unknown')) for m in not_installed)
                or '-',
                pending=', '.join('%s=%s' % kv for kv in sorted(pending.items())) or '-')
            return self._nc_install_failed('failed', detail, log=out, failed=not_installed or sorted(pending),
                                           release=True)

        self.write({
            'module_install_state': 'done',
            'module_install_last_ok': fields.Datetime.now(),
            'module_install_last_error': False,
            'module_install_failed_modules': False,
            'module_install_log': (out or '')[-4000:],
        })
        _logger.info("Installed and VERIFIED %s in tenant database %s", ', '.join(modules), db)
        self._health_close_activity('module_install_activity_id', self.env._("Installed and verified."))
        self._config_sync_enqueue()
        return True

    # ---- REQ-007 helpers ----------------------------------------------------
    @api.model
    def _nc_worker_identity(self):
        import os
        import socket
        return '%s pid %s' % (socket.gethostname(), os.getpid())

    @api.model
    def _nc_preflight_modules(self, modules):
        """Every module and dependency discoverable on THIS process's addons path and installable. Returns problems
        as 'module: reason' strings (empty = go)."""
        from odoo.modules.module import get_manifest, get_module_path
        from odoo.tools import config as odoo_config
        problems, seen = [], set()
        paths = odoo_config.get('addons_path') or ''

        def visit(name, chain):
            if name in seen:
                return
            seen.add(name)
            via = ' (needed by %s)' % ' <- '.join(chain) if chain else ''
            if not get_module_path(name, display_warning=False):
                problems.append('%s: not found on the addons path%s [%s]' % (name, via, paths))
                return
            manifest = get_manifest(name)
            if not manifest:
                problems.append('%s: folder found but no valid __manifest__.py%s' % (name, via))
                return
            if not manifest.get('installable', True):
                problems.append('%s: marked installable=False%s' % (name, via))
                return
            for dep in manifest.get('depends', []):
                visit(dep, [name] + chain)

        for module in modules:
            visit(module, [])
        return problems

    def _nc_module_states(self, db, modules):
        """{'requested': {name: state}, 'pending': {name: state}} read in an isolated odoo shell (read-only), or None
        when the read failed (never an assumption either way)."""
        script = (
            "import json\n"
            "req = {m.name: m.state for m in env['ir.module.module'].search([('name', 'in', %r)])}\n"
            "pen = {m.name: m.state for m in env['ir.module.module'].search("
            "[('state', 'in', ('to install', 'to upgrade', 'to remove'))])}\n"
            "print('NC_STATES=' + json.dumps({'requested': req, 'pending': pen}))\n" % (list(modules),)
        )
        cmd = ['odoo', 'shell'] + self._odoo_conn_args(db) + ['--log-level=error', '--no-http']
        try:
            out = self._run_odoo_subprocess(cmd, self.env._("module state verification"), stdin=script)
        except Exception as exc:  # noqa: BLE001 - reported by the caller
            _logger.warning("Module state verification failed for %s: %s", db, exc)
            return None
        import json
        for line in reversed((out or '').splitlines()):
            if line.strip().startswith('NC_STATES='):
                try:
                    return json.loads(line.strip()[len('NC_STATES='):])
                except ValueError:
                    return None
        return None

    def _nc_release_failed_install(self, db):
        """Cancel ONLY rows left in 'to install' (no schema yet). Returns (released, still_pending) or None."""
        self._assert_safe_db_name(db)
        script = self._nc_release_script()
        cmd = ['odoo', 'shell'] + self._odoo_conn_args(db) + ['--log-level=error', '--no-http']
        try:
            out = self._run_odoo_subprocess(cmd, self.env._("release failed install"), stdin=script)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("Releasing the failed install of %s failed: %s", db, exc)
            return None
        import json
        for line in reversed((out or '').splitlines()):
            if line.strip().startswith('NC_RELEASED='):
                data = json.loads(line.strip()[len('NC_RELEASED='):])
                return data['released'], data['pending']
        return None

    @api.model
    def _nc_release_script(self):
        """The text run in the tenant's `odoo shell`; a method so that a test runs it on the real module model."""
        return (
            "import json\n"
            "mods = env['ir.module.module'].search([('state', '=', 'to install')])\n"
            "names = sorted(mods.mapped('name'))\n"
            "mods.write({'state': 'uninstalled'})\n"
            "env.cr.commit()\n"
            "left = {m.name: m.state for m in env['ir.module.module'].search("
            "[('state', 'in', ('to install', 'to upgrade', 'to remove'))])}\n"
            "print('NC_RELEASED=' + json.dumps({'released': names, 'pending': left}))\n"
        )

    def _nc_install_failed(self, state, reason, log='', failed=None, release=False):
        """Record the failure honestly, release what is safe to release, and leave an alert on the tenant."""
        self.ensure_one()
        note = ''
        if release:
            result = self._nc_release_failed_install(self.database_name)
            if result is None:
                state = 'recovery_required'
                note = self.env._(" The workspace could not be checked after the failure: recovery required.")
            else:
                released, pending = result
                if released:
                    note = self.env._(" Released (cancelled, no schema change): %s.", ', '.join(released))
                if pending:
                    state = 'recovery_required'
                    note += self.env._(
                        " Still pending, left for an administrator (possible partial migration): %s.",
                        ', '.join('%s=%s' % kv for kv in sorted(pending.items())))
        message = (reason + note)[:2000]
        self.write({
            'module_install_state': state,
            'module_install_last_error': message[:255],
            'module_install_failed_modules': ','.join(failed or []) or False,
            'module_install_log': ((log or '') + '\n' + message)[-4000:],
        })
        _logger.error("Module install FAILED for tenant %s (%s) [%s]: %s",
                      self.company_name, self.database_name, state, message)
        if hasattr(self, 'message_post'):
            self.message_post(body=self.env._("Module installation %(state)s: %(msg)s", state=state, msg=message))
        self._health_open_activity('module_install_activity_id', self.env._("Module installation failed"), message)
        return False

    def action_retry_module_install(self):
        """Platform admin: retry after fixing the cause (same queue, same dedup key, same verified engine)."""
        for tenant in self:
            if tenant.module_install_state in ('preflight', 'running', 'verifying'):
                raise UserError(self.env._("An installation is still in progress for %s.", tenant.company_name))
        return self.action_install_licensed_modules()

    @api.model
    def _nc_cron_detect_stale_installs(self, minutes=60):
        """An installation nobody is working on any more is not trusted because its row says so: mark it RECOVERY
        REQUIRED and alert (the worker may have died mid-install).

        The states a job writes while it works are committed only with its result (queue_job forbids a commit inside a
        job), so a worker that dies leaves the tenant on 'queued'. The QUEUE JOB is what tells a waiting installation
        from an abandoned one: no live job (failed, cancelled, gone), or one started far longer ago than an install
        takes. Rows left in 'to install' are released only when no job can still be running."""
        limit = fields.Datetime.subtract(fields.Datetime.now(), minutes=minutes)
        abandoned = 0
        for tenant in self.search([('module_install_state', '=', 'queued'), ('write_date', '<', limit)]):
            job = self.env['queue.job'].sudo().search(
                [('identity_key', '=', 'nc-module-install-%s' % tenant.id)], order='id desc', limit=1)
            if job.state in ('pending', 'enqueued', 'wait_dependencies'):
                continue   # still waiting its turn; the queue itself is watched elsewhere
            running = job.state == 'started'
            if running and job.date_started and job.date_started > fields.Datetime.subtract(limit, minutes=minutes):
                continue
            tenant._nc_install_failed(
                'recovery_required' if running else 'failed',
                self.env._("The installation job ended without a result (job %(job)s: %(state)s).",
                           job=job.id or '-', state=job.state or self.env._("missing")),
                log=job.exc_info or '', release=not running)
            abandoned += 1
        stale = self.search([('module_install_state', 'in', ('preflight', 'running', 'verifying')),
                             ('module_install_started', '<', limit)])
        for tenant in stale:
            tenant._nc_install_failed(
                'recovery_required',
                self.env._("No progress for more than %(min)s minutes (worker %(worker)s); the job is presumed dead.",
                           min=minutes, worker=tenant.module_install_worker or '?'),
                release=False)
        return len(stale) + abandoned

    @api.model
    def _nc_cron_check_module_discovery(self):
        """Ask the RUNNER, before any customer does, whether it can find what tenants are licensed for. Queued on the
        provisioning channel on purpose: a cron may run in the web process, whose addons path is another file."""
        self.with_delay(channel=PROVISION_CHANNEL, description=self.env._("Check module discovery"),
                        identity_key='nc-module-discovery').nc_check_module_discovery()

    @api.model
    def nc_check_module_discovery(self):
        """Every licensed module of every ready tenant is discoverable by this process. Read-only on the tenants'
        databases (it reads folders); an incident opens one to-do per tenant and closes it when it is over."""
        broken = 0
        for tenant in self.search([('database_status', '=', 'ready')]):
            problems = tenant._nc_preflight_modules(tenant._nc_licensed_module_list())
            if not problems:
                if tenant.module_discovery_error:
                    tenant.module_discovery_error = False
                    tenant._health_close_activity('module_discovery_activity_id',
                                                  self.env._("Every licensed module is found again."))
                continue
            broken += 1
            message = '; '.join(problems)
            if tenant.module_discovery_error != message[:255]:
                tenant.module_discovery_error = message[:255]
            _logger.error("Module discovery: %s (%s) is licensed for modules this runner (%s) cannot install: %s",
                          tenant.company_name, tenant.database_name, self._nc_worker_identity(), message)
            tenant._health_open_activity(
                'module_discovery_activity_id', self.env._("Licensed modules cannot be installed"), message[:2000])
        return broken

    # ---- what may be installed -------------------------------------------
    def _nc_licensed_module_list(self):
        """The plan's modules, minus the ones every tenant already has.

        THE SECURITY BOUNDARY: read from the tenant's own record, never from a
        caller. `_nc_effective_module_list()` is the one authority on what a
        tenant is entitled to — the plan's modules UNION its country's
        localization package (#469) — so this cannot disagree with what
        provisioning installs or what config sync pushes.
        """
        self.ensure_one()
        return [m for m in self._nc_effective_module_list()
                if m not in CORE_TENANT_MODULES]

    def _nc_enqueue_module_install(self):
        """Queue the install for the ready tenants in `self`, one job EACH.

        Per-tenant jobs on purpose (#461): a single job covering a whole plan
        would make one tenant's failure decide the outcome for all of them, and
        the state fields are per tenant. Separate jobs keep the failures
        independent and individually retryable.

        Mirrors `_config_sync_enqueue` exactly — same channel, same
        identity_key shape, same "ready tenants only" rule — so the two halves
        of a plan change behave the same way and there is only one queueing
        idiom in this module to understand.
        """
        for tenant in self:
            if tenant.database_status != 'ready' or not tenant.database_name:
                continue
            if not tenant._nc_licensed_module_list():
                continue
            tenant.module_install_state = 'queued'
            tenant.with_delay(
                channel=PROVISION_CHANNEL,
                description=self.env._(
                    "Install licensed modules -> '%s'", tenant.database_name),
                # De-duplicates: while one install is pending for this tenant,
                # a second plan save does not stack another.
                identity_key='nc-module-install-%s' % tenant.id,
            ).run_module_install()

    @api.model
    def _nc_tenants_needing_module_install(self, plan):
        """Ready tenants on `plan` that license something beyond the core set.

        Used by the plan-side prompt so an admin is told which workspaces a
        module change still has to reach.
        """
        return self.search([
            ('plan_id', '=', plan.id),
            ('database_status', '=', 'ready'),
        ]).filtered(lambda t: t._nc_licensed_module_list())


class TenantEntitlementPush(models.Model):
    """Deliver an entitlement change to the tenant (#476).

    `ncollection.tenant._nc_push_entitlement_change()` is a no-op stub in
    ncollection_subscription, which cannot reach the queue or the install
    engine. This is where it does the work — through the SAME two hooks a plan
    edit already uses, so a per-tenant override reaches the tenant by exactly
    the route a plan change does: queued, deduplicated by identity_key, and
    retryable. No second install path, no second sync.
    """
    _inherit = 'ncollection.tenant'

    def write(self, vals):
        # A plan changed straight on the tenant (the tenant form) is an entitlement change like any other: the
        # subscription path (subscription.py) and a plan edit (config_sync.py) already deliver it; this one did
        # not, so the tenant was licensed for an application that was never installed (owner addendum, Payroll).
        # Same queue, same identity keys: when the subscription path also fires, the jobs de-duplicate.
        before = {}
        # tenants the subscription path delivers itself: kept on the cursor, never in a client context
        delivered = self.env.cr.cache.get('nc_entitlement_delivered', set())
        # the plan and the country both decide the entitlement (country-specific statutory modules)
        if ('plan_id' in vals or 'country_id' in vals) and not set(self.ids) <= delivered:
            before = {t.id: set(t._nc_effective_module_list()) for t in self}
        res = super().write(vals)
        if before:
            changed = self.filtered(lambda t: set(t._nc_effective_module_list()) != before.get(t.id, set()))
            changed.filtered(lambda t: t.database_status == 'ready' and t.database_name)._config_sync_enqueue()
            gaining = changed.filtered(lambda t: set(t._nc_effective_module_list()) - before.get(t.id, set()))
            if gaining:
                gaining._nc_enqueue_module_install()
        return res

    def _nc_push_entitlement_change(self):
        ready = self.filtered(
            lambda t: t.database_status == 'ready' and t.database_name)
        if not ready:
            return True
        # Licensing first: it is what Ring 1/Ring 2 read, so a REVOKED module
        # stops being reachable immediately rather than after an install job
        # that has nothing to do. A newly GRANTED module then needs installing,
        # and installing one that is already present is a no-op.
        ready._config_sync_enqueue()
        ready._nc_enqueue_module_install()
        return True
