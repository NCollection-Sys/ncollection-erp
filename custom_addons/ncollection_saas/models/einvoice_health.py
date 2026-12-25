# -*- coding: utf-8 -*-
"""The platform's overview of UAE e-invoicing across its tenants.

Every hour a job per tenant that is entitled to e-invoicing asks that tenant's own monitor
(``ncollection.admin.service.einvoice_health``, ncollection_uae_einvoicing) over the tenant-administration
channel. What comes back, and all that is kept here, is NUMBERS BY KIND: no company, document, party, amount
or message. Who may see a tenant's documents does not change: a platform administrator opens them only by
entering a company they are allowed in.

One to-do per tenant is opened when something there needs action, and closed when it is over (the shared
health-activity lifecycle of config_sync.py). A tenant that cannot be asked is reported as such, never as
healthy."""
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from .config_sync import _SYNC_CHANNEL
from .tenant_admin import _DB_RE, _PLATFORM_GROUP

_logger = logging.getLogger(__name__)

_MODULE = 'ncollection_uae_einvoicing'
_MAX_KINDS = 50
_MAX_NUMBER = 10 ** 9
_TELL_AFTER = 3  # hourly reads in a row that failed: a restart or an upgrade is not an incident


def _number(value):
    """A count from another database: a sane integer, or 0."""
    return value if type(value) is int and 0 <= value <= _MAX_NUMBER else 0


class Tenant(models.Model):
    _inherit = 'ncollection.tenant'

    nc_einvoice_state = fields.Selection(
        [('ok', 'Nothing needs attention'), ('warning', 'Look into it'), ('critical', 'Act now'),
         ('unreachable', 'Could not be read')],
        string='E-invoicing', readonly=True, copy=False, groups=_PLATFORM_GROUP)
    nc_einvoice_summary = fields.Text(string='E-invoicing problems', readonly=True, copy=False, groups=_PLATFORM_GROUP)
    nc_einvoice_read_at = fields.Datetime(string='E-invoicing read on', readonly=True, copy=False,
                                          groups=_PLATFORM_GROUP)
    nc_einvoice_sync_at = fields.Datetime(string='Received e-invoices last checked', readonly=True, copy=False,
                                          groups=_PLATFORM_GROUP)
    nc_einvoice_live = fields.Integer(string='Companies in production', readonly=True, copy=False,
                                      groups=_PLATFORM_GROUP)
    nc_einvoice_webhooks = fields.Integer(string='Companies with webhooks', readonly=True, copy=False,
                                          groups=_PLATFORM_GROUP)
    nc_einvoice_unread = fields.Integer(string='E-invoicing reads failed in a row', readonly=True, copy=False,
                                        groups=_PLATFORM_GROUP)
    nc_einvoice_activity_id = fields.Many2one('mail.activity', readonly=True, copy=False, ondelete='set null',
                                              groups=_PLATFORM_GROUP)

    def _nc_einvoice_label(self, kind):
        _ = self.env._
        return {
            'submission_failed': _("not sent"), 'submission_attention': _("sending stopped, a decision is needed"),
            'rejected': _("rejected and not corrected"), 'fta_failed': _("tax data not accepted"),
            'fta_late': _("FTA answer later than expected"), 'fta_overdue': _("no FTA answer for much too long"),
            'overdue': _("issue deadline passed"), 'deadline_near': _("issue deadline is near"),
            'authentication': _("credentials refused"), 'configuration': _("provider not usable as configured"),
            'connectivity': _("provider not reachable"), 'rate_limited': _("too many requests"),
            'jobs_stale': _("background jobs not running"), 'jobs_failed': _("background jobs failed"),
            'sync_overdue': _("received e-invoices not checked for"), 'backlog': _("work waiting in the queue"),
            'inbound_missing': _("received e-invoices not fetched"), 'stuck': _("without progress"),
            'inbound_review': _("received e-invoices waiting for review"),
            'polling_failed': _("status checks failing"), 'repeated_retries': _("sending retried again and again"),
            'inbound_none': self.env._("no provider delivers received e-invoices"),
            'provider_review': self.env._("the provider reported something to decide"),
            'route': self.env._("queued for a connection that is not in use"),
            'old_access': self.env._("a replaced connection cannot be read"),
            'quarantine': self.env._("a connection needs a review"),
            'drain': self.env._("a change of provider is not finished"),
            'tax_mapping': _("sales taxes without a VAT category"), 'duplicates': _("received again"),
        }.get(str(kind)) or _("other problems")

    def _nc_einvoice_store(self, answer):
        """Keep the numbers of one answer. Its shape is checked: it comes from another database."""
        self.ensure_one()
        rows = answer.get('alerts') if isinstance(answer, dict) else None
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            return self._nc_einvoice_unreadable('unexpected answer')
        lines, worst = [], 'ok'
        for row in sorted(rows[:_MAX_KINDS],
                          key=lambda row: (row.get('severity') != 'critical', str(row.get('kind')))):
            critical = row.get('severity') == 'critical'
            lines.append('%s %s: %d' % ('●' if critical else '○', self._nc_einvoice_label(row.get('kind')),
                                        _number(row.get('count'))))
            worst = 'critical' if critical else 'warning' if worst == 'ok' else worst
        unchecked = _number(answer.get('failed_checks'))
        if unchecked:  # silence about a company nobody could check is not good news
            lines.append('○ %s: %d' % (self.env._("companies that could not be checked"), unchecked))
            worst = 'warning' if worst == 'ok' else worst
        try:
            sync = fields.Datetime.to_datetime(answer.get('oldest_sync') or False)
        except (ValueError, TypeError):
            sync = False
        self.sudo().write({
            'nc_einvoice_state': worst, 'nc_einvoice_unread': 0, 'nc_einvoice_summary': '\n'.join(lines) or False,
            'nc_einvoice_read_at': fields.Datetime.now(), 'nc_einvoice_sync_at': sync,
            'nc_einvoice_live': _number(answer.get('live')), 'nc_einvoice_webhooks': _number(answer.get('webhooks'))})
        self._nc_einvoice_tell(worst == 'critical')
        return worst

    def _nc_einvoice_unreadable(self, reason):
        # the last numbers stay, with the moment they were read; the state says they are not current
        failed = self.sudo().nc_einvoice_unread + 1
        self.sudo().write({'nc_einvoice_state': 'unreachable', 'nc_einvoice_unread': failed})
        _logger.warning('E-invoicing health of %s could not be read: %s', self.database_name, reason)
        if failed >= _TELL_AFTER:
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
        return self.filtered(lambda tenant: tenant.database_status == 'ready'
                             and _DB_RE.fullmatch(tenant.database_name or '')
                             and _MODULE in tenant._nc_effective_module_list())

    def _nc_job_einvoice_health(self):
        """One tenant, on the platform's own behalf: the only method the platform calls without a person. The tenant
        renews its own alerts and answers with numbers; nothing else there can be reached this way."""
        self.ensure_one()
        tenant = self.sudo()
        if not tenant._nc_einvoice_entitled():
            return 'not entitled'
        try:
            answer = tenant._nc_admin_request(
                tenant.database_name, 'einvoice_health', {}, self.env.ref('base.user_root'))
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
        gone = self.sudo().search([('nc_einvoice_state', '!=', False), ('id', 'not in', entitled.ids)])
        gone.write({'nc_einvoice_state': False, 'nc_einvoice_summary': False, 'nc_einvoice_unread': 0})
        for tenant in gone:
            tenant._nc_einvoice_tell(False)

    def action_einvoice_health(self):
        """Read it now: a person asks, so the person must be allowed in this tenant (as for every other call)."""
        for tenant in self:
            tenant._nc_einvoice_store(tenant._nc_admin_call('einvoice_health'))
        return True
