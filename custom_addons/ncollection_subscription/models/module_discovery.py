# -*- coding: utf-8 -*-
"""Automatic, audited module discovery for the platform catalog (owner addendum, module management).

WHAT "DISCOVERED" MEANS. Odoo's own module table (``ir.module.module``) is the catalog: the plan picker and the tenant
module wizard both read it live through ``get_selectable_modules`` (#457), so nothing is kept in step by hand and there
is no whitelist. Odoo refreshes that table on every ``-i`` / ``-u`` of the platform database and from "Update Apps
List". This model adds the missing piece: a SCHEDULED refresh (and a "Discover now" button) that records what appeared,
disappeared or changed version, so a newly deployed module shows up without anyone running a command, and every change
to the catalog is traceable.

WHAT IS OFFERED (controlled, never "whatever is in a folder"). A module is offered to plans and tenants only if
  * its manifest opts in: ``'application': True`` or ``'nc_catalog': {'offer': True}``; ``{'offer': False}`` opts out;
  * it is installable and every dependency exists on this platform (``_nc_module_is_installable``);
  * it is not core, platform-only, a localization, a companion or gated (those have their own rules);
  * no other offered module declares ``'nc_catalog': {'replaces': [it]}`` (an NCollection app that wraps an engine,
    e.g. Payroll over OCA's bare ``payroll``, is offered instead of the engine; the engine still installs as its
    dependency, and a plan that already names it keeps it).
Installation, entitlement, config sync and permission profiles are the EXISTING pipeline (module_install.py,
config_sync.py, ncollection_core permission discovery): a module that is offered needs no code of its own to work.
"""
import hashlib
import logging
import os

import odoo.addons

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.exceptions import UserError
from odoo.modules.module import get_manifest
from odoo.tools import config

_logger = logging.getLogger(__name__)

# One discovery at a time on this database (cron + button + a second worker): a transaction-scoped advisory lock.
DISCOVERY_LOCK = 0x6E63_6D64      # 'ncmd'
FINGERPRINT_PARAM = 'ncollection.module_discovery.fingerprint'


def addons_fingerprint():
    """A digest of what is DEPLOYED: every module folder on the addons path with its manifest's size and mtime.

    Cheap (one directory listing per addons path, one stat per manifest), and it changes whenever a module is added,
    removed or its manifest edited, so skipping a scheduled scan on an unchanged fingerprint can never leave the
    catalog stale after a deployment."""
    digest = hashlib.sha256()
    raw = config.get('addons_path') or []
    paths = set(raw.split(',') if isinstance(raw, str) else raw) | set(odoo.addons.__path__)
    for path in sorted(p.strip() for p in paths if p and p.strip()):
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            manifest = os.path.join(entry.path, '__manifest__.py')
            try:
                st = os.stat(manifest)
            except OSError:
                continue
            digest.update(('%s|%s|%s|%s\n' % (path, entry.name, st.st_size, st.st_mtime_ns)).encode())
    return digest.hexdigest()


def nc_module_path(name):
    """The module's folder if it is deployed NOW, else None.

    A plain stat on purpose: Odoo caches manifest lookups per process (including 'not found'), and keeps a module's
    row after its folder is gone, so neither can tell whether a module can still be installed."""
    for root in odoo.addons.__path__:
        path = os.path.join(root, name)
        if os.path.isfile(os.path.join(path, '__manifest__.py')):
            return path
    return None


# parsed nc_catalog blocks keyed by the manifest file's identity (path, size, mtime): a deployment that changes the
# file changes the key, so this can never serve a stale answer; it only avoids re-parsing an unchanged file.
_META_CACHE = {}


def nc_catalog_meta(name):
    """The module's own ``nc_catalog`` manifest block ({} when absent, unreadable or not deployed).

    Read from the deployed file (never Odoo's per-process manifest cache), so a manifest edit counts at once."""
    path = nc_module_path(name)
    if not path:
        return {}
    try:
        st = os.stat(os.path.join(path, '__manifest__.py'))
        key = (path, st.st_size, st.st_mtime_ns)
        if key in _META_CACHE:
            return _META_CACHE[key]
        # get_manifest with mod_path reads the file itself (Manifest._from_path), not Odoo's per-process cache
        meta = (get_manifest(name, mod_path=path) or {}).get('nc_catalog') or {}
        meta = meta if isinstance(meta, dict) else {}
        _META_CACHE[key] = meta
        return meta
    except Exception:                       # pragma: no cover - a broken manifest is simply not offered
        return {}
    return meta if isinstance(meta, dict) else {}


class ModuleDiscovery(models.Model):
    _name = 'ncollection.module.discovery'
    _description = 'Module discovery run (platform catalog)'
    _order = 'id desc'

    run_at = fields.Datetime(default=fields.Datetime.now, readonly=True)
    trigger = fields.Selection([('cron', 'Scheduled'), ('manual', 'Manual')], readonly=True, required=True)
    user_id = fields.Many2one('res.users', readonly=True, default=lambda self: self.env.user)
    added = fields.Text(readonly=True, help='Modules that appeared on the addons path.')
    removed = fields.Text(readonly=True, help='Modules no longer on the addons path (kept by Odoo as uninstallable).')
    updated = fields.Text(readonly=True, help='Modules whose available version changed.')
    offered = fields.Text(readonly=True, help='What plans and tenants can be given after this run.')
    newly_offered = fields.Text(readonly=True)
    error = fields.Text(readonly=True)

    @api.model
    def _nc_snapshot(self):
        Module = self.env['ir.module.module'].sudo().with_context(active_test=False)
        return {m.name: (m.state, m.installed_version) for m in Module.search([])}

    @api.model
    def _nc_offered_names(self):
        catalog = self.env['ncollection.subscription.plan'].get_selectable_modules()['optional']
        return sorted(e['name'] for e in catalog)

    @api.model
    def _nc_run(self, trigger='cron'):
        """Refresh Odoo's module list, then record the difference. Idempotent: a run with nothing new records nothing
        (scheduled) or an empty line (manual, so the operator sees it ran)."""
        cr = self.env.cr
        cr.execute('SELECT pg_try_advisory_xact_lock(%s)', [DISCOVERY_LOCK])
        if not cr.fetchone()[0]:
            return self._nc_busy(trigger, self.env._('Another module discovery is running.'))
        Module = self.env['ir.module.module'].sudo()
        pending = Module.search([('state', 'in', ('to install', 'to upgrade', 'to remove'))])
        if pending:
            # an install / upgrade is underway on this database: its own loader refreshes the list when it finishes.
            # WARNING, not INFO: rows left by a crashed -u would otherwise block the catalog silently forever.
            _logger.warning('module discovery waits: modules pending %s', ', '.join(pending.mapped('name'))[:500])
            return self._nc_busy(trigger, self.env._('A module installation or upgrade is in progress.'))
        Params = self.env['ir.config_parameter'].sudo()
        fingerprint = addons_fingerprint()
        if trigger == 'cron' and fingerprint == Params.get_param(FINGERPRINT_PARAM):
            return self.browse()            # nothing deployed since the last successful scan: no registry work
        before, offered_before = self._nc_snapshot(), set(self._nc_offered_names())
        error = False
        try:
            with cr.savepoint():
                # never wait behind a concurrent -u holding the module rows: fail this run, the next one retries
                cr.execute("SET LOCAL lock_timeout = '10s'")
                Module.update_list()
                cr.execute('SET LOCAL lock_timeout = DEFAULT')   # only the scan waits at most 10s
                Params.set_param(FINGERPRINT_PARAM, fingerprint)
        except Exception as exc:            # recorded, never raised into the scheduler
            _logger.exception("module discovery: update_list failed")
            error = str(exc)[:2000]
        after = self._nc_snapshot()
        offered = self._nc_offered_names()
        added = sorted(set(after) - set(before))
        # gone = was offered and its folder is no longer deployed (Odoo keeps the row, so this is the honest signal)
        # compared with the LAST recorded run: the live catalog already hides a module whose folder is gone
        last = self.sudo().search([('offered', '!=', False)], limit=1)
        previously = set(last.offered.split(', ')) if last else offered_before
        removed = sorted(n for n in previously | offered_before if n not in offered and not nc_module_path(n))
        updated = sorted(n for n in set(after) & set(before) if after[n][1] != before[n][1])
        newly = sorted(set(offered) - offered_before)
        if trigger == 'cron' and not (added or removed or updated or newly or error):
            return self.browse()
        if trigger == 'cron' and error and not (added or removed or updated or newly):
            last = self.sudo().search([], limit=1)
            if last.error == error:
                return self.browse()        # the same failure again: one line, not one per hour
        run = self.sudo().create({
            'trigger': trigger, 'added': ', '.join(added) or False, 'removed': ', '.join(removed) or False,
            'updated': ', '.join(updated) or False, 'offered': ', '.join(offered), 'newly_offered': ', '.join(newly)
            or False, 'error': error})
        _logger.info("module discovery: %d added, %d removed, %d updated, %d newly offered", len(added),
                     len(removed), len(updated), len(newly))
        return run

    @api.model
    def _nc_busy(self, trigger, why):
        _logger.info('module discovery skipped: %s', why)
        if trigger == 'manual':
            raise UserError(self.env._('Module discovery did not run: %s Try again in a moment.', why))
        return self.browse()

    @api.model
    def _cron_nc_discover_modules(self):
        self._nc_run('cron')

    def action_nc_discover_now(self):
        # a list header button: called with the selected rows (possibly none), so not @api.model
        # Rule 4: the menu is system-admin only, and so is the method (a header button is callable over RPC by anyone)
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(self.env._('Only a system administrator can run module discovery.'))
        run = self._nc_run('manual')
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'view_mode': 'form', 'res_id': run.id,
                'target': 'current'}
