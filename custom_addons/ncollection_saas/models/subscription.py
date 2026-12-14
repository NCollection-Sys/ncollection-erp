# -*- coding: utf-8 -*-
"""Auto-provisioning trigger (P2-T02).

Activating a subscription must yield a working tenant with zero manual steps.
The trigger lives here (ncollection_saas), not in ncollection_subscription,
because only this layer may depend on queue_job / the provisioning engine
(two-layer separation, Rule 3): the subscription module owns the lifecycle
state machine; the SaaS layer reacts to it.
"""

import logging

from odoo import models

_logger = logging.getLogger(__name__)


class Subscription(models.Model):
    _inherit = 'ncollection.subscription'

    # Subscription status -> the tenant lifecycle status that mirrors it. The
    # tenant status is what config-sync projects into the tenant DB, where the
    # P2-T03 interstitial gates access — so the subscription lifecycle must
    # drive it. 'trial' needs no tenant move (the tenant is already 'trial').
    _TENANT_STATUS_METHOD = {
        'active': 'action_activate',
        'suspended': 'action_suspend',
        'expired': 'action_expire',
    }

    def _drive_tenant_status(self, target):
        """Move the tenant lifecycle to mirror the subscription, going through
        the tenant's own guarded transition (which enqueues config-sync so the
        interstitial updates). Fail-soft: a tenant-state guard never blocks the
        subscription transition."""
        self.ensure_one()
        tenant = self.tenant_id
        if not tenant or tenant.status == target:
            return
        method = self._TENANT_STATUS_METHOD.get(target)
        if method and target in tenant._ALLOWED_TRANSITIONS.get(tenant.status, set()):
            getattr(tenant, method)()

    def action_activate(self):
        """draft/trial -> active: auto-provision the tenant, then mirror the
        tenant to 'active' (also the trial-conversion path)."""
        res = super().action_activate()
        for sub in self:
            sub._trigger_provisioning()
            sub._drive_tenant_status('active')
        return res

    def action_start_trial(self):
        """draft -> trial: provision so the trial has full plan access; no
        invoice is raised (billing does not hook the trial)."""
        res = super().action_start_trial()
        for sub in self:
            sub._trigger_provisioning()
        return res

    def action_suspend(self):
        """-> suspended: block tenant access via the P2-T03 interstitial."""
        res = super().action_suspend()
        for sub in self:
            sub._drive_tenant_status('suspended')
        return res

    def action_reactivate(self):
        """-> active: restore tenant access (reactivation, incl. during grace)."""
        res = super().action_reactivate()
        for sub in self:
            sub._drive_tenant_status('active')
        return res

    def action_terminate(self):
        """-> terminated: project a terminal, access-blocked tenant."""
        res = super().action_terminate()
        for sub in self:
            sub._drive_tenant_status('expired')
        return res

    def write(self, vals):
        """A plan change on a subscription (upgrade/downgrade) propagates to the
        tenant: it keeps tenant.plan_id (the config source of truth, matching
        the provisioning seed) in step, then pushes the new module set / limits
        into the tenant workspace (P2-T03).

        A plan that LICENSES MORE also has to INSTALL more, exactly like a plan edit (#461, config_sync.py): licensing
        alone shows an application that does not exist in the tenant's database. Installs are queued only for tenants
        whose licensed set grew; a downgrade re-pushes licensing and never uninstalls (module_install.py)."""
        before = {}
        if 'plan_id' in vals:
            before = {sub.tenant_id.id: set(sub.tenant_id._nc_effective_module_list())
                      for sub in self if sub.tenant_id}
        res = super().write(vals)
        if 'plan_id' in vals:
            to_sync = self.env['ncollection.tenant']
            for sub in self:
                tenant = sub.tenant_id
                # only the tenant's CURRENT subscription drives its plan
                if tenant and tenant.subscription_id == sub and tenant.plan_id != sub.plan_id:
                    # this method delivers the change itself (below): the tenant hook must not deliver it twice
                    marks = self.env.cr.cache.setdefault('nc_entitlement_delivered', set())
                    marks.add(tenant.id)
                    try:
                        tenant.plan_id = sub.plan_id
                    finally:
                        marks.discard(tenant.id)
                if tenant:
                    to_sync |= tenant
            to_sync._config_sync_enqueue()
            gaining = to_sync.filtered(lambda t: set(t._nc_effective_module_list()) - before.get(t.id, set()))
            if gaining:
                gaining._nc_enqueue_module_install()
        return res

    def _trigger_provisioning(self):
        """Create + enqueue a provisioning job for this subscription's tenant.

        Idempotent and safe to call repeatedly:
        - only fires for a tenant not already provisioned/provisioning,
        - never creates a second job while one is queued/running/done,
        - generates a routable DB name if the tenant lacks one.
        Enqueues on the dedicated runner (async); the manual "Provision" button
        remains available on the job for retries.
        """
        self.ensure_one()
        tenant = self.tenant_id
        if not tenant or tenant.database_status not in ('not_provisioned', 'error'):
            return
        # The approval gate, enforced at the trigger as well as in the engine:
        # a pending (or rejected) registration never even gets a job record.
        if tenant.registration_state != 'approved':
            return
        Job = self.env['ncollection.provisioning.job']
        live = Job.search([
            ('tenant_id', '=', tenant.id),
            ('status', 'in', ('queued', 'running', 'done')),
        ], limit=1)
        if live:
            return  # a job is already pending / running / succeeded
        # A RETRY re-runs the job that failed instead of stacking a second
        # record beside it: the engine already knows how to heal its own failed
        # attempt (it clears the zombie database that attempt left behind), so
        # reusing the job keeps one record, one log and one identity_key per
        # tenant no matter how many times the administrator presses retry.
        job = Job.search([
            ('tenant_id', '=', tenant.id),
            ('status', '=', 'failed'),
        ], order='id desc', limit=1)
        if job:
            # Back to queued, so the workspace shows "Provisioning" again while
            # the retry runs instead of "Failed" until it finishes.
            job.write({'status': 'queued', 'completed_at': False})
            job._append_log(tenant.env._("Retry requested by %s.", tenant.env.user.name))
        else:
            db_name = tenant._ensure_database_name()
            job = Job.create({'tenant_id': tenant.id, 'database_name': db_name})
        _logger.info("Provisioning tenant %s -> database '%s' (job %s)",
                     tenant.company_name, job.database_name, job.id)
        job.action_run()
