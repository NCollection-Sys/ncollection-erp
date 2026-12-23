# -*- coding: utf-8 -*-
"""The platform's overview of UAE e-invoicing across its tenants.

Every hour a job per tenant that is entitled to e-invoicing asks that tenant's own monitor
(``ncollection.admin.service.einvoice_health``, ncollection_uae_einvoicing) over the tenant-administration channel. What
comes back, and all that is kept here, is NUMBERS BY KIND: no company, document, party, amount or message. Who may see a
tenant's documents does not change: a platform administrator opens them only by entering a company they are allowed in.

One to-do per tenant is opened when something there needs action, and closed when it is over (the shared health-activity
lifecycle of config_sync.py). A tenant that cannot be asked is reported as such, never as healthy."""
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from .config_sync import _SYNC_CHANNEL

_logger = logging.getLogger(__name__)

_MODULE = 'ncollection_uae_einvoicing'
_MAX_KINDS = 50


class Tenant(models.Model):
    _inherit = 'ncollection.tenant'

    nc_einvoice_state = fields.Selection(
        [('ok', 'Nothing needs attention'), ('warning', 'Look into it'), ('critical', 'Act now'),
         ('unreachable', 'Could not be read')],
        string='E-invoicing', readonly=True, copy=False)
    nc_einvoice_summary = fields.Text(string='E-invoicing problems', readonly=True, copy=False)
    nc_einvoice_read_at = fields.Datetime(string='E-invoicing read on', readonly=True, copy=False)
    nc_einvoice_sync_at = fields.Datetime(string='Received e-invoices last checked', readonly=True, copy=False)
    nc_einvoice_live = fields.Integer(string='Companies in production', readonly=True, copy=False)
    nc_einvoice_webhooks = fields.Integer(string='Companies with webhooks', readonly=True, copy=False)
    nc_einvoice_activity_id = fields.Many2one('mail.activity', readonly=True, copy=False, ondelete='set null')

    def _nc_einvoice_label(self, kind):
        _ = self.env._
        return {
            'submission_failed': _("not sent"), 'submission_attention': _("sending stopped, a decision is needed"),
            'rejected': _("rejected and not corrected"), 'fta_failed': _("tax data not accepted"),
            'overdue': _("issue deadline passed"), 'deadline_near': _("issue deadline is near"),
            'authentication': _("credentials refused"), 'configuration': _("provider not usable as configured"),
            'connectivity': _("provider not reachable"), 'rate_limited': _("too many requests"),
            'jobs_stale': _("background jobs not running"), 'jobs_failed': _("background jobs failed"),
            'sync_overdue': _("received e-invoices not checked for"), 'backlog': _("work waiting in the queue"),
            'inbound_missing': _("received e-invoices not fetched"), 'stuck': _("without progress"),
            'inbound_review': _("received e-invoices waiting for review"),
            'polling_failed': _("status checks failing"), 'repeated_retries': _("sending retried again and again"),
            'tax_mapping': _("sales taxes without a VAT category"), 'duplicates': _("received again"),
        }.get(kind, kind)

    def _nc_einvoice_store(self, answer):
        """Keep the numbers of one answer. Its shape is checked: it comes from another database."""
        self.ensure_one()
        rows = answer.get('alerts') if isinstance(answer, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            return self._nc_einvoice_unreadable('unexpected answer')
        lines, worst = [], 'ok'
        for row in sorted(rows[:_MAX_KINDS], key=lambda row: (row.get('severity') != 'critical', str(row.get('kind')))):
            kind, number = str(row.get('kind'))[:40], row.get('count')
            critical = row.get('severity') == 'critical'
            lines.append('%s %s: %d' % ('●' if critical else '○', self._nc_einvoice_label(kind),
                                        number if isinstance(number, int) else 0))
            worst = 'critical' if critical else 'warning' if worst == 'ok' else worst

        def number(key):
            return answer[key] if isinstance(answer.get(key), int) else 0
        try:
            sync = fields.Datetime.to_datetime(answer.get('oldest_sync') or False)
        except (ValueError, TypeError):
            sync = False
        self.sudo().write({
            'nc_einvoice_state': worst, 'nc_einvoice_summary': '\n'.join(lines) or False,
            'nc_einvoice_read_at': fields.Datetime.now(), 'nc_einvoice_sync_at': sync,
            'nc_einvoice_live': number('live'), 'nc_einvoice_webhooks': number('webhooks')})
        self._nc_einvoice_tell(worst == 'critical')
        return worst

    def _nc_einvoice_unreadable(self, reason):
        # the last numbers stay, with the moment they were read; the state says they are not current
        self.sudo().write({'nc_einvoice_state': 'unreachable'})
        _logger.warning('E-invoicing health of %s could not be read: %s', self.database_name, reason)
        self._nc_einvoice_tell(True)
        return 'unreachable'

    def _nc_einvoice_tell(self, needed):
        if needed:
            self._health_open_activity(
                'nc_einvoice_activity_id', self.env._("UAE e-invoicing needs action"),
                self.env._("Open E-Invoicing Health for the numbers. The details are inside the company."))
        else:
            self._health_close_activity('nc_einvoice_activity_id', self.env._("E-invoicing recovered."))

    def _nc_einvoice_entitled(self):
        return self.filtered(lambda tenant: tenant.database_status == 'ready' and tenant.database_name
                             and _MODULE in tenant._nc_effective_module_list())

    def _nc_job_einvoice_health(self):
        """One tenant, on the platform's own behalf: the only method the platform calls without a person, and it reads
        numbers only."""
        self.ensure_one()
        tenant = self.sudo()
        if not tenant._nc_einvoice_entitled():
            return 'not entitled'
        try:
            answer = tenant._nc_admin_request(tenant.database_name, 'einvoice_health', {}, self.env.ref('base.user_root'))
        except UserError as exc:
            return tenant._nc_einvoice_unreadable(str(exc)[:200])
        return tenant._nc_einvoice_store(answer)

    @api.model
    def _cron_einvoice_health(self):
        """Enqueue only: the tenants are asked by jobs."""
        tenants = self.sudo().search([('database_status', '=', 'ready')])
        entitled = tenants._nc_einvoice_entitled()
        for tenant in entitled:
            tenant.with_delay(channel=_SYNC_CHANNEL, description="E-invoicing health of '%s'" % tenant.database_name,
                              identity_key='nc-einvoice-health-%s' % tenant.id)._nc_job_einvoice_health()
        gone = (tenants - entitled).filtered('nc_einvoice_state')
        gone.write({'nc_einvoice_state': False, 'nc_einvoice_summary': False})
        for tenant in gone:
            tenant._nc_einvoice_tell(False)

    def action_einvoice_health(self):
        """Read it now: a person asks, so the person must be allowed in this tenant (as for every other call)."""
        for tenant in self:
            tenant._nc_einvoice_store(tenant._nc_admin_call('einvoice_health'))
        return True
