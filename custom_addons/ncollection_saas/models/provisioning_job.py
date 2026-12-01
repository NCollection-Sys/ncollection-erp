# -*- coding: utf-8 -*-
"""Provisioning engine (P2-T01) — turns a queued ncollection.provisioning.job
into a login-ready tenant database, or rolls back cleanly.

Isolation (ARCHITECTURE_DATA_PLATFORM §10, ARCHITECTURE_SECURITY §11):
- Runs OFF the HTTP workers via OCA queue_job (`action_run` -> with_delay).
- NEVER opens an ORM cursor on a tenant DB from the admin process (Rule 3):
  the tenant DB is created and seeded through isolated `odoo` SUBPROCESSES;
  rollback drops it via a direct psycopg2 maintenance connection.
- Secure by default: strict name sanitisation + reserved-word list + collision
  check + per-hour quota; the tenant admin is seeded with a forced password
  reset (no known initial password).
"""

import logging
import os
import re
import time
from datetime import timedelta

import psycopg2
import psycopg2.errors

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import config

from .tenant_release import STATUS_PATH

# Intra-package (platform-layer) import — the KDF + master env-var name live with
# the config-sync push code. The PLATFORM derives each tenant's config-sync key and
# hands only the derived value to the seed subprocess, so the master never enters
# the tenant context and the seed needs no cross-package import (#212).
from .config_sync import _SYNC_KEY_ENV, _TENANT_KEY_ENV, derive_tenant_key
from .saas_subprocess import DB_NAME_RE, RESERVED_DB_NAMES

_logger = logging.getLogger(__name__)


# DB_NAME_RE (strict: lowercase alphanumeric, letter-initial, 3–63 chars, NO
# underscore) and RESERVED_DB_NAMES (ARCHITECTURE_DATA_PLATFORM §2) are imported
# from the mixin above — one definition, so the allowlist cannot drift (#243).
#
# _CLEANUP_NAME_RE is a PERMISSIVE variant that stays local because it is used by
# the DESTRUCTIVE cleanup guards only (retry-sweep + rollback). Those must be able
# to drop a database THIS engine could have created — including a legacy underscore
# name left by a job from before DB_NAME_RE was tightened (#211). Validation stays
# strict via DB_NAME_RE; cleanup must not strand a zombie DB just because the format
# rule got stricter after that DB was created (#214).
_CLEANUP_NAME_RE = re.compile(r'^[a-z][a-z0-9_]{2,62}$')

# Always installed into a tenant DB (base + license/config + branding + auth
# hardening). ncollection_auth (P1-T19) gives every tenant the idle-session-timeout
# logout + the ncollection.auth.log login-audit trail by default — baseline security,
# not a paid tier (#178). Forward-only: existing tenants are backfilled via #218.
# Its deps (auth_signup, auth_session_timeout, web) are pulled automatically by Odoo
# and are already on the addons path (OCA server-auth).
CORE_TENANT_MODULES = ('base', 'ncollection_core', 'ncollection_branding', 'ncollection_auth')

QUOTA_PARAM = 'ncollection_saas.provisioning_quota_per_hour'
DEFAULT_QUOTA = 20
PROVISION_CHANNEL = 'root.provisioning'
SEED_SCRIPT = os.path.join(
    os.path.dirname(__file__), '..', 'scripts', 'provisioning', 'seed_tenant.py'
)
# #469: proves the country localization actually took, in the tenant DB.
VERIFY_LOCALIZATION_SCRIPT = os.path.join(
    os.path.dirname(__file__), '..', 'scripts', 'provisioning',
    'verify_localization.py'
)
# Requirement 04: loads the country chart on the still-empty database (the same script as "Apply localization").
APPLY_LOCALIZATION_SCRIPT = os.path.join(
    os.path.dirname(__file__), '..', 'scripts', 'provisioning', 'apply_localization.py'
)
# Feature parity: proves every provisioned module is installed, current and has its views active.
VERIFY_MODULES_SCRIPT = os.path.join(
    os.path.dirname(__file__), '..', 'scripts', 'provisioning', 'verify_modules.py'
)
# NOTE: the 30-min subprocess cap now lives with the runner it belongs to,
# saas_subprocess.SUBPROCESS_TIMEOUT. A copy left here would be read as
# authoritative and edited by someone expecting it to take effect — which is
# precisely the silent-divergence bug #243 exists to remove.


class ProvisioningJob(models.Model):
    # The subprocess mixin carries the isolated-odoo + maintenance-DB
    # primitives (#243). Before this, provisioning kept its own copies and a
    # guard-test policed the two for drift; one definition removes the class of
    # bug the guard existed for.
    # _name is REQUIRED here, not decorative. odoo/models.py MetaModel.__new__
    # only defaults _name to _inherit when _inherit is a STRING:
    #     if _inherit and isinstance(_inherit, str):
    #         attrs.setdefault('_name', _inherit)
    # With a LIST and no _name it falls through to deriving the name from the
    # CLASS name — ProvisioningJob -> 'provisioning.job' — so this class would
    # silently define a brand-new, empty model instead of extending
    # ncollection.provisioning.job. It surfaced as "action_run is not a valid
    # action" when the view loaded, not as an import error.
    # Odoo core follows the same rule: mail/models/res_partner.py declares
    # _name = 'res.partner' explicitly even though _inherit[0] is 'res.partner'.
    # With a LIST _inherit, always set _name — there is no exception.
    _name = 'ncollection.provisioning.job'
    _inherit = ['ncollection.provisioning.job',
                'ncollection.saas.subprocess.mixin']

    # ---- entry points ----------------------------------------------------

    def action_run(self):
        """Enqueue provisioning on the dedicated queue channel (off HTTP workers).

        identity_key de-duplicates: while a job is already pending on the queue,
        a second enqueue for the same job is dropped — closing the double-run
        window that could otherwise let one run's fresh DB be dropped by another.
        """
        for job in self:
            job._check_quota()
            job.with_delay(
                channel=PROVISION_CHANNEL,
                description=self.env._("Provision tenant DB '%s'", job.database_name),
                identity_key='nc-provision-job-%s' % job.id,
            ).run_provisioning()
        return True

    def action_run_sync(self):
        """Run the engine inline (manual button / tests). Same engine, no queue."""
        for job in self:
            job.run_provisioning()
        return True

    # ---- the engine ------------------------------------------------------

    def run_provisioning(self):
        """Validate -> create DB -> seed -> done, rolling back on any failure.

        Public so OCA queue_job can serialise + call it in the runner worker.

        Safety (P2-T02): only the DB THIS run creates is ever dropped on
        failure — a pre-existing database (a live tenant, or the platform DB
        itself) is never touched. A retry of a failed job first clears the
        zombie left by its own previous attempt, so retries heal cleanly.

        "ITS OWN" IS PROVEN, NOT GUESSED. Before creating a database the engine
        durably records that THIS job is about to (see _nc_mark_db_owned). A
        database that carries that record is this job's leftover — from a failed
        rollback, or from a worker killed mid-run and re-queued — and is cleared
        before the retry. A database WITHOUT it is somebody else's: a live
        tenant, a restore, a name collision. That one is never dropped, on the
        first run or on any retry, however many times the button is pressed.
        """
        self.ensure_one()
        # Status guard: never re-run a completed job; skip one already running
        # under another worker (visible once that run commits).
        if self.status == 'done':
            raise UserError(self.env._(
                "Job for database '%s' is already done; refusing to re-run.", self.database_name))
        if self.status == 'running':
            return True
        # ONE run at a time, proven by the database rather than by the status: 'running' is written in THIS transaction
        # and is invisible to another worker until the run ends, so two runs of the same job (a re-queue while the
        # first was still building) both passed the guard above, and the second "cleared its own leftover" - the
        # database the first was creating (production job 6). The row lock is held for the whole run; a concurrent run
        # cannot take it (or finds the row changed since its snapshot) and steps aside without touching anything.
        if not self._nc_lock_for_run():
            _logger.info("Provisioning job %s is already being run by another worker; skipped.", self.id)
            return True
        # THE APPROVAL GATE. A self-registered company has no database until an
        # administrator approves it, and this is the one place every path —
        # queue runner, manual button, tests — passes through, so the rule is
        # enforced here and not merely hidden in the UI. Refused BEFORE the job
        # is marked running: an unapproved request is not a failed provisioning.
        if self.tenant_id.registration_state != 'approved':
            raise UserError(self.env._(
                "Tenant '%s' has not been approved; refusing to create its "
                "database.", self.tenant_id.company_name))
        db = self.database_name
        self._set_status('running', self.env._("Provisioning started for database '%s'.", db))
        # sudo(): authorises the guarded 'provisioning'/'ready' status transitions
        # (ncollection.tenant, #228). env.su is not RPC-spoofable, unlike a context
        # key — the engine is trusted platform code.
        self.tenant_id.sudo().write({'database_status': 'provisioning'})
        created = False
        try:
            if self._nc_db_is_owned(db) and self._safe_to_drop(db):
                # An earlier attempt of THIS job began building this database
                # and never finished — its rollback failed, or its worker was
                # killed and the job re-queued. The ownership record is what
                # makes it safe to drop: start from a clean slate rather than
                # fail on our own leftovers or, worse, build on a half-installed
                # database.
                self._drop_database(db)
                self._append_log(self.env._(
                    "Cleared the database left by this job's previous, "
                    "unfinished attempt."))

            self._validate_db_name(db)
            self._append_log(self.env._("Name validated."))
            # A valid administrator USERNAME is required (never the email), and
            # it is checked here — before the database exists — so a missing
            # one fails fast, visibly, and leaves nothing behind to clean up.
            self.tenant_id._nc_require_admin_login()

            timings = []
            modules = self._module_list()
            created = True  # from here on, a failure owns the DB we are creating
            # Durable BEFORE the database exists, in its own transaction, so it
            # survives a killed worker (this job's own transaction would not).
            self._nc_mark_db_owned(db)
            setup_url = None
            started = time.monotonic()
            self._run_odoo_init(db, modules)
            timings.append(('database + modules', time.monotonic() - started))
            self._append_log(
                self.env._("Database created; modules installed: %s", ', '.join(modules)))

            # #469: prove the localization TOOK, before the tenant is seeded and
            # handed over. The localization hook is fail-soft by design (it must
            # never break an install), so a silent failure leaves a UAE tenant on
            # the generic USD chart with every module reporting success — which
            # is exactly what happened before this ticket. A failure here rolls
            # the database back and leaves the job retryable, rather than
            # delivering books that are wrong for the country.
            step = time.monotonic()
            # Requirement 04 (Egypt): a country whose l10n module has no hook of its own (only the UAE has one)
            # stayed on Odoo's generic fallback chart. The database is still EMPTY here - the one safe moment -
            # so the same script the "Apply localization" button runs loads the country's chart, currency and
            # company country (a no-op on a company already on it, e.g. a UAE tenant after its own hook).
            self._apply_localization_at_creation(db)
            self._verify_localization(db)
            timings.append(('localization check', time.monotonic() - step))

            # Feature parity: every module of the `-i` really installed, current, views active (`odoo -i` exits 0
            # having skipped a module). A tenant is never READY on standard screens the platform does not show.
            step = time.monotonic()
            self._verify_modules(db, modules)
            timings.append(('module check', time.monotonic() - step))

            step = time.monotonic()
            setup_url = self._seed_tenant(db)
            timings.append(('seed', time.monotonic() - step))
            self._append_log(
                self.env._("Tenant seeded: admin (forced reset), workspace config, branding."))
            # Measured, not guessed: where a provisioning run spends its time (the install dominates; see
            # docs/markdown/TENANT_URLS.md "Provisioning time").
            self._append_log(self.env._(
                "Timing: %(detail)s; total %(total)ss.",
                detail='; '.join('%s %ds' % (label, seconds) for label, seconds in timings),
                total=int(time.monotonic() - started)))

            # VALIDATING: the database exists and is seeded, but stays held (maintenance page for everybody but the
            # platform's own bearer) until its release gate says it matches the code, it answers a real page, and
            # it has been opened. A failure here rolls the database back like any other step.
            self.tenant_id.sudo().write({'database_status': 'validating'})
            self._nc_validate_release(db)
            self._mark_done(setup_url=setup_url)
        except Exception as exc:  # noqa: BLE001 - engine must catch to roll back
            # Record the failure WITHOUT re-raising: re-raising would make both
            # the queue runner and the HTTP button roll the transaction back and
            # lose the 'failed' status, the log, and the admin alert (leaving the
            # job stuck at 'running'). Returning normally lets the transaction
            # commit the recorded failure. The failed job stays retryable via
            # the Provision button. Programmatic callers get False.
            self._persist_failure(db, created, exc)
            return False
        return True

    # ---- steps -----------------------------------------------------------

    def _validate_db_name(self, db):
        """Reject injection / overwrite / reserved names before any side effect.

        DELIBERATELY NOT the mixin's ``_assert_safe_db_name`` (#243). They look
        like duplicates and encode OPPOSITE requirements about existence:

          * this one CREATES a database, so an existing name is a collision and
            must be rejected (the ``_database_exists`` check below);
          * the mixin's guard is used by fleet migration, which UPGRADES
            databases that must ALREADY exist — rejecting them would refuse
            every real target.

        Unifying them silently breaks one caller or the other, and neither
        failure is loud: provisioning would build over a live tenant DB, or a
        fleet migration would refuse to run. The shared parts (the regex, the
        reserved set, the subprocess and maintenance-DB helpers) ARE unified —
        it is only this existence rule that differs.
        """
        if not db or not DB_NAME_RE.fullmatch(db):
            raise ValidationError(self.env._(
                "Invalid database name '%s': must match ^[a-z][a-z0-9]{2,62}$.", db))
        if db in RESERVED_DB_NAMES or db == self.env.cr.dbname:
            # Never let a tenant name collide with a reserved word or the
            # platform DB itself (the platform DB is not in the static reserved
            # set because it is deployment-specific — read it at runtime).
            raise ValidationError(self.env._("Database name '%s' is reserved.", db))
        if self._database_exists(db):
            raise ValidationError(self.env._("Database '%s' already exists (collision).", db))

    def _module_list(self):
        """Core tenant modules + everything the tenant is entitled to.

        `_nc_effective_module_list` is the plan's modules UNION the country's
        localization package (#469). The localization modules HAVE to be in
        this list rather than arriving later as a module install: Odoo's
        `account` install schedules a deferred `try_loading('generic_coa')`, so
        a tenant that gets its l10n module afterwards has already taken the USD
        placeholder chart, and loading the real chart then means loading it
        OVER existing accounting data — the one case that is genuinely unsafe.
        Installing them in the SAME `-i` means the localization post_init runs
        while the database is still empty and cancels that pending fallback.
        """
        modules = list(CORE_TENANT_MODULES)
        for m in self.tenant_id._nc_effective_module_list():
            if m not in modules:
                modules.append(m)
        return modules

    def _run_odoo_init(self, db, modules):
        """Create + initialise the DB in an ISOLATED odoo subprocess."""
        cmd = ['odoo'] + self._odoo_conn_args(db) + [
            '-i', ','.join(modules),
            '--without-demo=True', '--stop-after-init', '--no-http',
            '--max-cron-threads=0',
        ]
        # The new database is HELD by its release gate from the install's own commit (ncollection_core's
        # post_init_hook reads this), so it is never routable before _nc_validate_release has opened it.
        env = dict(os.environ, NC_RELEASE_HOLD='provisioning')
        env.pop(_SYNC_KEY_ENV, None)   # like the seed: no subprocess touching a tenant database needs the master
        self._run_odoo_subprocess(cmd, self.env._("database init"), env=env)

    def _nc_validate_release(self, db):
        """VALIDATING -> READY, entirely through the new tenant's own release gate over HTTP (Rule 3):

        1. its state: the modules it holds are exactly the code's (compatible) and it is held for provisioning;
        2. a real page: ``GET /web/login`` as the platform (its bearer passes the provisioning hold) answers 200;
        3. open it: the gate lifts the hold only because the database is compatible, and answers READY.

        Anything else raises, so the engine rolls the new database back: the tenant never became routable."""
        tenant = self.tenant_id
        code, body = tenant._nc_release_call(STATUS_PATH)
        state = tenant._nc_release_record(code, body)
        if code != 200 or not body.get('compatible') or body.get('hold') != 'provisioning':
            raise UserError(self.env._(
                "Release validation failed for '%(db)s': the new database is %(state)s.\n%(detail)s",
                db=db, state=state, detail=tenant.nc_release_detail or ''))
        page = tenant._nc_release_page('/web/login')
        if page != 200:
            raise UserError(self.env._(
                "Release validation failed for '%(db)s': its sign-in page answered HTTP %(code)s.",
                db=db, code=page or '-'))
        state = tenant._nc_release_open()
        if state != 'ready':
            raise UserError(self.env._(
                "Release validation failed for '%(db)s': it could not be opened (%(state)s).", db=db, state=state))
        self._append_log(self.env._(
            "Release validated: the modules match the code, the sign-in page answers, the workspace is open (READY)."))

    def _verify_modules(self, db, modules):
        """Assert every provisioned module is installed, current, views active (verify_modules.py)."""
        with open(VERIFY_MODULES_SCRIPT, encoding='utf-8') as fh:
            script = fh.read()
        env_vars = os.environ.copy()
        env_vars.pop(_SYNC_KEY_ENV, None)
        env_vars['NC_EXPECTED_MODULES'] = ','.join(modules)
        cmd = ['odoo', 'shell'] + self._odoo_conn_args(db) + ['--no-http', '--log-level=error']
        out = self._run_odoo_subprocess(cmd, self.env._("module check"), stdin=script, env=env_vars)
        detail = next((line for line in (out or '').splitlines() if line.startswith('MODULES_OK=')), '')
        if not detail:
            raise UserError(self.env._("Module check printed no result for '%s'.", db))
        self._append_log(self.env._("Modules verified: %s", detail[len('MODULES_OK='):]))

    def _apply_localization_at_creation(self, db):
        """Load the tenant's country chart on its NEW, empty database (the apply script refuses a database holding
        entries, and is idempotent). No-op without a localization package."""
        package = self.tenant_id._nc_localization_package()
        if not package:
            return
        with open(APPLY_LOCALIZATION_SCRIPT, encoding='utf-8') as fh:
            script = fh.read()
        env_vars = os.environ.copy()
        env_vars.pop(_SYNC_KEY_ENV, None)
        env_vars.update({
            'NC_LOC_CHART': package['chart_template'],
            'NC_LOC_CURRENCY': package['currency'],
            'NC_LOC_COUNTRY': self.tenant_id.country_id.code or '',
            'NC_LOC_FORCE': '',
        })
        cmd = ['odoo', 'shell'] + self._odoo_conn_args(db) + ['--no-http', '--log-level=error']
        self._run_odoo_subprocess(cmd, self.env._("localization"), stdin=script, env=env_vars)

    def _verify_localization(self, db):
        """Assert the tenant really ended up on its country's chart + currency.

        No-op for a tenant with no localization package — that is a normal,
        supported state, and it is how every tenant provisioned before #469.
        """
        package = self.tenant_id._nc_localization_package()
        if not package:
            return
        with open(VERIFY_LOCALIZATION_SCRIPT, encoding='utf-8') as fh:
            script = fh.read()
        env_vars = os.environ.copy()
        # Scrub the config-sync master exactly as _seed_tenant does: no
        # subprocess touching a tenant database ever needs it.
        env_vars.pop(_SYNC_KEY_ENV, None)
        env_vars.update({
            'NC_LOC_CHART': package['chart_template'],
            'NC_LOC_CURRENCY': package['currency'],
        })
        # --no-http: a shell step must never start a server. With `workers > 0` in the config (production) it would
        # start a prefork server and bind :8069, which the runner itself holds (OSError: Address already in use).
        cmd = ['odoo', 'shell'] + self._odoo_conn_args(db) + ['--no-http', '--log-level=error']
        out = self._run_odoo_subprocess(
            cmd, self.env._("localization check"), stdin=script, env=env_vars)
        detail = next((line for line in (out or '').splitlines()
                       if line.startswith('LOCALIZATION_OK=')), '')
        self._append_log(self.env._(
            "Localization verified (%(country)s): %(result)s",
            country=package['name'],
            result=detail[len('LOCALIZATION_OK='):] or 'ok'))

    def _seed_tenant(self, db):
        """Seed admin (forced reset) + workspace.config + branding via odoo shell.

        Runs in an isolated subprocess (no cross-DB ORM from the admin process).
        Tenant data is passed through the environment to the seed script.
        Returns the password-setup URL the seed printed (or None) so the caller
        can put it in the welcome email — computed in the tenant DB, where the
        reset token is valid.
        """
        tenant = self.tenant_id
        plan = tenant.plan_id
        with open(SEED_SCRIPT, encoding='utf-8') as fh:
            script = fh.read()
        env_vars = os.environ.copy()
        # #212: derive the per-tenant config-sync bearer HERE (platform side, where
        # the master legitimately lives) and pass ONLY the derived value to the seed.
        # Scrub the master from the subprocess env so it never enters the tenant
        # context; the seed just stores the hash of what it is handed — no KDF, no
        # cross-package import back into the platform addon.
        master = env_vars.pop(_SYNC_KEY_ENV, None)
        env_vars.update({
            'NC_COMPANY': tenant.company_name or 'Tenant',
            'NC_ADMIN_EMAIL': tenant.email or '',
            # USERNAME and EMAIL are separate and the login NEVER falls back to
            # the email: run_provisioning refuses a tenant without a valid
            # username before any side effect (_nc_require_admin_login).
            'NC_ADMIN_LOGIN': tenant._nc_admin_login(),
            # An operator-chosen password, applied ONCE and then erased from the
            # platform record (see _mark_done). Empty keeps the hardened default:
            # an unguessable password nobody is told, plus a forced reset.
            'NC_ADMIN_PASSWORD': tenant.sudo().admin_password or '',
            # A self-registered customer's password arrives as a one-way HASH
            # (never plaintext — see Tenant.admin_password_hash). The seed
            # installs it directly, so the customer signs in with the password
            # they chose.
            'NC_ADMIN_PASSWORD_HASH': tenant.sudo().admin_password_hash or '',
            # #451: an unset Text field is ORM False, not '' -- os.fsencode()
            # (used by subprocess.run's env= encoding) then raises "expected
            # str, bytes or os.PathLike object, not bool" and the whole
            # provisioning run is rolled back. Coalesce like config_sync.py:269
            # already does for this same field.
            # #469: plan UNION localization package, same value config sync
            # pushes — so the first seed and the first reconcile agree.
            'NC_ALLOWED_MODULES': ','.join(tenant._nc_effective_module_list()),
            'NC_PLAN_CODE': plan.code if plan else '',
            'NC_MAX_USERS': str(plan.max_users if plan else 1),
            # Project the TENANT status (trial/active/suspended/expired) — the
            # effective access state P2-T03's sync + interstitial key on, and the
            # only enum that carries 'suspended'. Keeps the initial seed and the
            # ongoing config sync consistent (no first-reconcile drift).
            'NC_SUB_STATUS': tenant.status or 'active',
            'NC_PORTAL_URL': tenant.portal_url or self._portal_url(db),
        })
        if master:
            env_vars[_TENANT_KEY_ENV] = derive_tenant_key(master, db)
        # `shell` MUST be the first argument (odoo <subcommand> <options>).
        # --no-http: a shell step must never start a server. With `workers > 0` in the config (production) it would
        # start a prefork server and bind :8069, which the runner itself holds (OSError: Address already in use).
        cmd = ['odoo', 'shell'] + self._odoo_conn_args(db) + ['--no-http', '--log-level=error']
        out = self._run_odoo_subprocess(
            cmd, self.env._("tenant seed"), stdin=script, env=env_vars)
        self._log_dev_credentials(out)
        return self._parse_setup_url(out)

    def _log_dev_credentials(self, stdout):
        """DEV ONLY (#475): surface the seed's temporary credentials.

        Reached only when NC_DEV_SEED_PASSWORD is set, because the seed prints
        this line only on that path — there is no production code path here.
        Recorded on the job log (where an operator looks) and at WARNING level
        (so it is impossible to miss in a log that was never meant to carry a
        password).
        """
        detail = next((line[len('SEED_DEV_CREDENTIALS='):]
                       for line in (stdout or '').splitlines()
                       if line.startswith('SEED_DEV_CREDENTIALS=')), '')
        if not detail:
            return
        _logger.warning(
            "DEV MODE: tenant '%s' was seeded with the NC_DEV_SEED_PASSWORD "
            "temporary password and NO forced reset — %s. Never set this "
            "variable outside local development.", self.database_name, detail)
        self._append_log(self.env._(
            "DEV MODE — temporary credentials (no forced reset): %s", detail))

    @staticmethod
    def _parse_setup_url(stdout):
        """Extract the SEED_SETUP_URL=<url> line the seed script prints, if any."""
        for line in (stdout or '').splitlines():
            if line.startswith('SEED_SETUP_URL='):
                return line[len('SEED_SETUP_URL='):].strip() or None
        return None

    # ---- ownership of a database we are building ---------------------------
    # Stored as a system parameter (one row per database name) rather than a
    # column on the job: the job row is locked by the running transaction, and a
    # second connection writing it would wait forever for the very transaction
    # that is waiting on it. A parameter row is a different lock entirely.
    _OWNED_DB_PREFIX = 'ncollection_saas.owned_db.'

    def _nc_set_owned_param(self, db, value):
        """Write the ownership record in a transaction of its OWN, so it is
        durable the moment it is written and survives this job being killed.
        Under --test-enable everything shares the test's single transaction
        (Odoo core makes the same distinction), so the record also rolls back
        with the test instead of leaking into the database."""
        key = self._OWNED_DB_PREFIX + db
        if config['test_enable']:
            self.env['ir.config_parameter'].sudo().set_param(key, value)
            return
        with self.env.registry.cursor() as cr:
            api.Environment(cr, SUPERUSER_ID, {})['ir.config_parameter'].set_param(key, value)

    def _nc_mark_db_owned(self, db):
        """Record, durably, that this job is about to create `db`."""
        self._nc_set_owned_param(db, str(self.id))

    def _nc_db_is_owned(self, db):
        """True only if the record says THIS job began building `db`."""
        row = self.env['ir.config_parameter'].sudo().search(
            [('key', '=', self._OWNED_DB_PREFIX + db)], limit=1)
        return bool(row) and row.value == str(self.id)

    def _nc_unmark_db_owned(self, db):
        """The database is finished (or deliberately dropped): the record has
        done its job and must not outlive it."""
        self._nc_set_owned_param(db, False)

    def _safe_to_drop(self, db):
        """Destructive-cleanup gate. Only ever drop a name that (a) this engine
        could have created, (b) is NOT a reserved word or the platform DB itself,
        and (c) actually exists. The reserved/self-db exclusion is load-bearing for
        the retry-sweep, which runs BEFORE _validate_db_name: a job manually created
        with database_name == the platform DB must never let a retry drop it."""
        return bool(
            db and _CLEANUP_NAME_RE.fullmatch(db)
            and db not in RESERVED_DB_NAMES and db != self.env.cr.dbname
            and self._database_exists(db))

    def _rollback(self, db, created):
        """Drop the half-provisioned DB — but ONLY if this run created it.

        `created` is True only once the engine has passed name validation and
        started _run_odoo_init, i.e. the database is one we are building. A
        failure BEFORE that (e.g. a name collision with an existing database)
        leaves `created` False, so a pre-existing tenant — or the platform DB —
        is never dropped (P2-T02 data-loss guard; SECURITY §11).
        """
        if not created:
            return
        try:
            if self._safe_to_drop(db):
                self._drop_database(db)
                self._nc_unmark_db_owned(db)
                self._append_log(self.env._("Rolled back: dropped database '%s'.", db))
        except Exception as exc:  # noqa: BLE001
            self._append_log(self.env._(
                "Rollback WARNING: could not drop %(db)s: %(err)s", db=db, err=exc))
            _logger.exception("Rollback failed for %s", db)

    def _persist_failure(self, db, created, exc):
        """Drop the DB we own (never a pre-existing one), record the failure on
        the job + tenant, and alert the admins. The caller returns instead of
        re-raising so the transaction commits this state."""
        self._rollback(db, created)
        self._append_log(self.env._("FAILED: %s", exc))
        self.write({'status': 'failed', 'completed_at': fields.Datetime.now()})
        self.tenant_id.write({'database_status': 'error'})
        self.tenant_id._notify_provisioning_failure(self.log)
        _logger.warning("Provisioning failed for database %s: %s", db, exc)

    # ---- infrastructure helpers -----------------------------------------

    def _database_exists(self, db):
        conn = psycopg2.connect(**self._db_conn_params('postgres'))
        try:
            cur = conn.cursor()
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db,))
            return cur.fetchone() is not None
        finally:
            conn.close()

    # ---- quota + status --------------------------------------------------

    def _check_quota(self):
        limit = int(self.env['ir.config_parameter'].sudo().get_param(QUOTA_PARAM, DEFAULT_QUOTA))
        if limit <= 0:
            return  # cap disabled
        since = fields.Datetime.now() - timedelta(hours=1)
        recent = self.search_count([('created_at', '>=', since)])
        if recent > limit:
            raise UserError(self.env._(
                "Provisioning quota exceeded: %(n)s jobs in the last hour (limit %(limit)s).",
                n=recent, limit=limit))

    def _nc_lock_for_run(self):
        """Lock this job's row for the rest of the transaction; False if another transaction holds it or has changed
        it since this one's snapshot (REPEATABLE READ). The failed attempt is contained in a savepoint."""
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(
                    "SELECT id FROM ncollection_provisioning_job WHERE id = %s FOR UPDATE NOWAIT", [self.id])
        except (psycopg2.errors.LockNotAvailable, psycopg2.errors.SerializationFailure):
            return False
        return True

    def _set_status(self, status, message):
        self.write({'status': status})
        self._append_log(message)

    def _append_log(self, message):
        stamp = fields.Datetime.to_string(fields.Datetime.now())
        line = "[%s] %s" % (stamp, message)
        self.log = (self.log + "\n" + line) if self.log else line

    def _portal_url(self, db):
        """The tenant's workspace URL: the platform's one tenant-URL builder, so what the welcome email and the
        tenant's own web.base.url say is what the tenant list, Company Entry and the routing layer say. Empty when no
        base domain is configured (the caller then simply has no portal URL to record; nothing is invented)."""
        return self.tenant_id._nc_public_origin(label=self.tenant_id._nc_subdomain_label() or db) or ''

    def _mark_done(self, setup_url=None):
        """Success: job done, tenant ready + active, portal URL set, welcome
        email queued (P2-T02 point 3)."""
        db = self.database_name
        self._nc_unmark_db_owned(db)
        self.write({'status': 'done', 'completed_at': fields.Datetime.now()})
        tenant = self.tenant_id
        # sudo(): authorises the guarded 'ready' transition (#228, not RPC-spoofable).
        tenant.sudo().write({
            'database_status': 'ready',
            'portal_url': tenant.portal_url or self._portal_url(db),
        })
        # The first config push, now that the tenant is ready: it is the push whose response advertises the tenant's
        # capabilities, after which the same sync job sends the platform's System Branding (system_branding_sync.py).
        # Without it only a TRIAL tenant was synced here (through action_activate below); a tenant created active
        # showed the shipped default branding until the nightly reconcile. Same queue and identity key as every other
        # trigger, so the activation's enqueue below does not stack a second job.
        tenant._config_sync_enqueue()
        # #476: the tenant's own database now holds the credential, so the
        # platform stops holding it. The window in which a usable tenant password
        # sits on the platform database is exactly the queue latency, not forever.
        tenant._nc_clear_admin_password()
        if tenant.onboarding_stage == 'signup':
            tenant.onboarding_stage = 'setup'
        # Align the tenant lifecycle with its now-active subscription (guarded:
        # only the trial->active transition; leave any other state untouched).
        if tenant.status == 'trial':
            tenant.action_activate()
        tenant._send_welcome_email(setup_url)
        # Track the tenant's platform subdomain + wildcard-cert expiry (P2-T06).
        # Best-effort: a hiccup here must not fail a good provision — the weekly
        # reconciliation cron (_cron_scan_ssl_expiry) backfills any record missed.
        try:
            self.env['ncollection.domain']._sync_for_tenant(tenant)
        except Exception:  # pylint: disable=broad-except
            _logger.warning(
                "Domain record sync failed for tenant '%s' "
                "(will self-heal via the weekly cron).", db, exc_info=True)
        self._append_log(self.env._("DONE — tenant database is login-ready."))

    def _mark_failed(self):
        self.write({'status': 'failed', 'completed_at': fields.Datetime.now()})
        self.tenant_id.write({'database_status': 'error'})
