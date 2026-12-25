# -*- coding: utf-8 -*-
"""Monitoring of UAE e-invoicing: what needs a person, per company, and what to do about it.

* **One alert per company and kind**, enforced by the database, with how many records it concerns. A condition that
  lasts does not repeat itself: its alert stays open and is updated. When the condition is gone the alert is resolved
  by itself; when it comes back a new one is opened, so the history shows both.
* **An alert names no document, no party and no amount.** It carries a kind, a number and dates; the button opens the
  records themselves, under the reader's own rights.
* **It does not depend on what it watches.** The check reads this database only, runs in its own cron and not in the
  job queue, so a queue that stopped is reported. The dashboard checks again when it is opened, and says when the
  scheduled check itself stopped.
* **The platform sees numbers only**, summed over the companies of the workspace (:class:`AdminService`), through the
  existing service channel."""

import logging
from datetime import timedelta

import psycopg2

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from ..lib import adapter_contract as contract
from ..lib.routing_policy import OUTGOING
from .guards import without_unsafe_defaults
from .health import FAILURE_KINDS
from .modes import FTA_OPEN, MODES
from .transport import CHANNEL

_logger = logging.getLogger(__name__)

MANAGER = 'ncollection_uae_einvoicing.group_einvoice_manager'
QUEUE_LATE = timedelta(minutes=30)
CRON_LATE = timedelta(minutes=30)
INBOUND_LATE = timedelta(hours=1)
DELIVERY_LATE = timedelta(hours=24)
CONNECTIVITY_AFTER = timedelta(minutes=15)
REPEATED_TRIES = 4
POLL_FAILURES = 3
DEADLINE_DAYS = 7
RECENT = timedelta(days=7)
DRAIN_LATE = timedelta(days=1)
DAILY_READS = timedelta(days=45)
ANSWER_AWAITED = timedelta(days=90)  # an answer that never came is reported this long, then it is history
JOB_RETRIED = timedelta(days=1)  # work that is queued again by the schedule: an old failure says nothing any more
HISTORY_DAYS = 365
CRONS = ('cron_einvoice_transport', 'cron_einvoice_inbound')

# kind -> (severity, label). The order is the order of the dashboard within a severity
KINDS = [
    ('submission_failed', 'critical', 'Not sent: every attempt failed'),
    ('submission_attention', 'critical', 'Sending stopped: a decision is needed'),
    ('rejected', 'critical', 'Rejected e-invoices not corrected yet'),
    ('fta_failed', 'critical', 'Tax data not accepted'),
    ('fta_overdue', 'critical', 'No FTA answer for much too long'),
    ('overdue', 'critical', 'Issue deadline passed'),
    ('authentication', 'critical', 'The provider refuses the credentials'),
    ('configuration', 'critical', 'The provider cannot be used as configured'),
    ('jobs_stale', 'critical', 'Background jobs are not running'),
    ('sync_overdue', 'critical', 'Received e-invoices were not checked for'),
    ('provider_review', 'critical', 'The provider reported something that needs a decision'),
    ('route', 'critical', 'E-invoices queued for a connection that is not in use'),
    ('old_access', 'critical', 'A replaced connection cannot be read any more'),
    ('quarantine', 'critical', 'A connection needs a review'),
    ('drain', 'warning', 'A change of provider is not finished'),
    ('inbound_none', 'warning', 'No service provider delivers received e-invoices'),
    ('jobs_failed', 'warning', 'Background jobs failed'),
    ('stuck', 'warning', 'E-invoices without progress'),
    ('fta_late', 'warning', 'FTA answer later than expected'),
    ('inbound_missing', 'warning', 'Received e-invoices not fetched yet'),
    ('inbound_review', 'warning', 'Received e-invoices waiting for review'),
    ('connectivity', 'warning', 'The provider cannot be reached'),
    ('rate_limited', 'warning', 'The provider limits the number of requests'),
    ('polling_failed', 'warning', 'Status checks keep failing'),
    ('backlog', 'warning', 'Work is waiting in the queue'),
    ('repeated_retries', 'warning', 'Sending is being retried again and again'),
    ('deadline_near', 'warning', 'Issue deadline is near'),
    ('tax_mapping', 'warning', 'Sales taxes without a VAT category'),
    ('duplicates', 'warning', 'The same e-invoice was received again'),
]
SEVERITY = {kind: severity for kind, severity, _label in KINDS}
SEVERITIES = [('critical', 'Act now'), ('warning', 'Look into it')]
HEALTH_KINDS = {'authentication', 'configuration', 'rate_limited', 'connectivity'}

E, SUB, INBOUND = 'ncollection.einvoice', 'ncollection.einvoice.submission', 'ncollection.einvoice.inbound'


class EInvoiceAlert(models.Model):
    _name = 'ncollection.einvoice.alert'
    _description = 'UAE e-invoicing alert'
    _inherit = ['mail.thread', 'mail.activity.mixin']  # a to-do needs both; nothing is posted or tracked
    _order = 'severity, id desc'
    _rec_name = 'kind'

    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True, ondelete='cascade')
    kind = fields.Selection([(kind, label) for kind, _severity, label in KINDS], string='Problem', required=True,
                            readonly=True)
    severity = fields.Selection(SEVERITIES, required=True, readonly=True)
    state = fields.Selection([('open', 'Open'), ('acknowledged', 'Being handled'), ('resolved', 'Resolved')],
                             string='Alert state', default='open', required=True, readonly=True, index=True)
    record_count = fields.Integer(string='Records', readonly=True)
    first_seen_at = fields.Datetime(string='Since', readonly=True)
    last_seen_at = fields.Datetime(string='Last seen', readonly=True)
    resolved_at = fields.Datetime(string='Resolved on', readonly=True)
    acknowledged_by = fields.Many2one('res.users', string='Handled by', readonly=True)
    advice = fields.Text(string='What to do', compute='_compute_advice')

    _one_per_problem = models.UniqueIndex("(company_id, kind) WHERE state <> 'resolved'",
                                          'A problem of a company has one alert.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("Alerts are written by the e-invoicing monitor only."))
        return super(EInvoiceAlert, without_unsafe_defaults(self, ()).with_context(
            mail_create_nolog=True, mail_create_nosubscribe=True)).create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._("Alerts are written by the e-invoicing monitor only."))
        return super().write(vals)

    @api.depends('kind')
    @api.depends_context('lang')
    def _compute_advice(self):
        _ = self.env._
        advice = {
            'submission_failed': _("Open the e-invoice, correct what its findings say and submit it again."),
            'submission_attention': _("Check the document at the provider, then restart the submission."),
            'rejected': _("Read the findings, then use Correct and resubmit."),
            'fta_failed': _("Ask the provider for the reason before anything is corrected."),
            'fta_overdue': _("Ask the provider whether the tax data was reported. Do not send the e-invoice again: a "
                             "missing answer is not a refusal."),
            'fta_late': _("Refresh the status to ask again. A missing answer is neither an acceptance nor a "
                          "refusal: do not send the e-invoice again."),
            'overdue': _("Submit or correct these e-invoices first."),
            'authentication': _("Set the credentials again, then check the connection. Nothing is sent until then."),
            'configuration': _("Open the service provider: the connection check names what is missing."),
            'jobs_stale': _("Tell the system operator: the background worker or its schedule stopped."),
            'sync_overdue': _("Check the connection on the service provider. Nothing is lost: the next check reads "
                              "everything since the last one."),
            'provider_review': self.env._(
                "Open the e-invoice: it shows the provider's word. Ask the provider what happened before "
                "anything is corrected or sent again."),
            'route': self.env._(
                "They are not sent by themselves. An activation administrator takes them back on the old "
                "connection; then submit them again."),
            'old_access': self.env._(
                "Its answers are still awaited. Renew its credentials, or settle every open one with the "
                "provider's written statement."),
            'quarantine': self.env._("Open the connection: it says why. Nothing is sent through it."),
            'inbound_none': self.env._(
                "The service provider in use is not known to deliver received e-invoices here. Read them "
                "in its own portal, or choose another provider."),
            'drain': self.env._("New e-invoices are not accepted until the change is finished or cancelled."),
            'jobs_failed': _("Tell the system operator: a job stopped with an error and does not repeat itself."),
            'stuck': _("Open them and refresh the status. If nothing changes, ask the provider."),
            'inbound_missing': _("The provider lists them but they were not read yet. Check the connection."),
            'inbound_review': _("Open them: each says what is missing, for example the supplier or a tax."),
            'connectivity': _("Nothing to do at first: it is tried again by itself. If it lasts, ask the provider."),
            'rate_limited': _("Lower the requests per minute on the service provider, or check less often."),
            'polling_failed': _("Open the e-invoices and refresh one to see the reason."),
            'backlog': _("If the number does not fall, tell the system operator."),
            'repeated_retries': _("Open them to see the reason. Correct it before the last attempt."),
            'deadline_near': _("Submit these e-invoices in the next days."),
            'tax_mapping': _("Classify each sales tax in the tax mapping; invoices that use it are blocked."),
            'duplicates': _("Nothing was booked twice. Tell the sender if it repeats."),
        }
        for alert in self:
            alert.advice = advice.get(alert.kind, '')

    # ------------------------------------------------------------------ what is wrong, from this database only
    @api.model
    def _nc_domains(self, company):
        """``{kind: (model, domain)}`` of the conditions that are about records: counted by the check, opened by the
        button."""
        now = fields.Datetime.now()
        today = self.env[E]._nc_today()
        mine, late = Domain('company_id', '=', company.id), now - QUEUE_LATE
        current = mine & Domain('superseded_by_id', '=', False)
        channel = mine & Domain('channel', '=', CHANNEL)
        waiting = channel & Domain('state', 'in', ('pending', 'enqueued')) & (
            Domain('eta', '=', False) | Domain('eta', '<=', now))
        refused = (Domain('submission_state', '=', 'asp_rejected') | Domain('mls_state', '=', 'rejected')
                   | Domain('exchange_state', '=', 'rejected_by_buyer_asp'))
        # an invoice cancelled in the books before the provider ever took it, or after it was refused, needs nothing
        kept = Domain('move_id.state', '!=', 'cancel')
        followed = (Domain('einvoice_id.superseded_by_id', '=', False)
                    & Domain('einvoice_id.mls_state', '!=', 'rejected'))
        warn, late_after = self.env['ncollection.einvoice.config']._nc_fta_limits(company)
        # what a provider's interface cannot tell is not waited for: it is said on the document instead
        connections = self.env['ncollection.einvoice.provider'].sudo().search([('company_id', '=', company.id)])
        silent = {capability: Domain('provider_id', 'not in', connections.filtered(
            lambda record: record.adapter and capability not in record._nc_capabilities()).ids)
            for capability in ('tax_evidence', 'message_status')}
        # a document the buyer's side refused is reported to the authority all the same: its answer is owed too
        unanswered = (mine & Domain('state', '=', 'done') & Domain('einvoice_id.superseded_by_id', '=', False)
                      & Domain('einvoice_id.submission_state', '=', 'asp_accepted')
                      & Domain('einvoice_id.fta_state', 'in', FTA_OPEN) & silent['tax_evidence'])
        return {
            'provider_review': (SUB, mine & Domain('review_code', '!=', False)),
            'submission_failed': (E, current & kept & Domain('submission_state', '=', 'permanent_failure')),
            'submission_attention': (SUB, mine & Domain('state', '=', 'attention')),
            'rejected': (E, current & kept & refused),
            'fta_failed': (E, current & Domain('fta_state', '=', 'report_failed')),
            'overdue': (E, mine & Domain('is_overdue', '=', True)),
            'deadline_near': (E, current & kept & Domain('submission_state', '=', 'not_submitted')
                              & Domain('local_state', '!=', 'not_required') & Domain('issue_deadline', '>=', today)
                              & Domain('issue_deadline', '<=', today + timedelta(days=DEADLINE_DAYS))),
            'stuck': (SUB, mine & (
                Domain('state', 'in', ('queued', 'retry_wait')) & Domain('next_attempt_at', '<', late)
                | Domain('state', '=', 'in_flight') & Domain('lease_until', '<', late)
                | Domain('state', '=', 'done') & Domain('next_poll_at', '<', now - INBOUND_LATE)
                | Domain('state', '=', 'done') & Domain('last_attempt_at', '<', now - DELIVERY_LATE)
                & Domain('awaiting_send', '=', True)
                | Domain('state', '=', 'done') & Domain('last_attempt_at', '<', now - DELIVERY_LATE)
                & silent['message_status'] & followed
                & Domain('einvoice_id.exchange_state', 'in', ('pending', 'retrying'))
                # the daily reads ended (day 45) and the receiving side's answer is still missing
                | Domain('state', '=', 'done') & silent['message_status'] & followed
                & (Domain('next_poll_at', '=', False) | Domain('last_attempt_at', '<', now - DAILY_READS))
                & Domain('last_attempt_at', '>=', now - ANSWER_AWAITED)
                & Domain('last_attempt_at', '<', now - DELIVERY_LATE)
                & Domain('einvoice_id.mls_state', '=', 'pending')
                & Domain('einvoice_id.exchange_state', '=', 'delivered'))),
            # accepted by the provider, and nothing known from the tax authority. Never called accepted or refused
            'fta_late': (SUB, unanswered & Domain('last_attempt_at', '<=', now - warn)
                         & Domain('last_attempt_at', '>', now - late_after)),
            'fta_overdue': (SUB, unanswered & Domain('last_attempt_at', '<=', now - late_after)
                            & Domain('last_attempt_at', '>=', now - ANSWER_AWAITED)),
            'repeated_retries': (SUB, mine & Domain('state', '=', 'retry_wait')
                                 & Domain('attempt_count', '>=', REPEATED_TRIES)),
            'polling_failed': (SUB, mine & Domain('state', '=', 'done')
                               & Domain('poll_failures', '>=', POLL_FAILURES)),
            'inbound_review': (INBOUND, mine & Domain('state', 'in', ('review', 'unmatched', 'validation_failed'))
                               | mine & Domain('state', 'in', ('received', 'validating', 'matching', 'ready'))
                               & Domain('create_date', '<', now - INBOUND_LATE)),
            'duplicates': (INBOUND, mine & Domain('state', '=', 'duplicate')
                           & Domain('create_date', '>=', now - RECENT)),
            'inbound_missing': ('queue.job', channel & Domain('method_name', '=', '_nc_job_fetch')
                                & Domain('state', 'not in', ('done', 'cancelled'))
                                & Domain('date_created', '<', now - INBOUND_LATE)),
            'jobs_failed': ('queue.job', channel & Domain('state', '=', 'failed') & (
                Domain('method_name', '=', '_nc_job_fetch') | Domain('date_created', '>=', now - JOB_RETRIED))),
            'backlog': ('queue.job', waiting & Domain('date_created', '<', late)
                        & (Domain('eta', '=', False) | Domain('eta', '<', late))),
        }

    @api.model
    def _nc_findings(self, company):
        """``{kind: number}`` of what is wrong for ``company`` now."""
        found, now = {}, fields.Datetime.now()
        for kind, (model, domain) in self._nc_domains(company).items():
            found[kind] = self.env[model].sudo().search_count(domain)
        config = self.env['ncollection.einvoice.config'].sudo().search([('company_id', '=', company.id)], limit=1)
        found['tax_mapping'] = len(config.unmapped_sale_tax_ids) if config.enabled else 0
        connections = self.env['ncollection.einvoice.provider'].sudo().search([('company_id', '=', company.id)])
        found.update(self._nc_connection_findings(connections))
        for provider in connections.filtered(lambda record: record.adapter and record._nc_ready()):
            self._nc_access_findings(provider, found, now)
        return {kind: number for kind, number in found.items() if number}

    @api.model
    def _nc_connection_findings(self, connections):
        now, found = fields.Datetime.now(), {}
        found['quarantine'] = len(connections.filtered(
            lambda record: record.nc_link_state == 'quarantined' or record._nc_identity_lost()))
        found['quarantine'] += self.env[SUB].sudo().search_count([  # taken over without a claim on its number
            ('provider_id', 'in', connections.ids), ('fiscal_key', '=', False), ('superseded', '=', False),
            ('state', 'not in', ('rejected', 'dead', 'withdrawn'))])
        found['inbound_none'] = int(
            any(record.nc_link_state in OUTGOING for record in connections)
            and not any(record._nc_listens() and 'inbound' in record._nc_capabilities() for record in connections))
        found['route'] = self.env[SUB].sudo().search_count([
            ('provider_id', 'in', connections.ids), ('state', 'in', ('queued', 'retry_wait')),
            ('provider_id.nc_link_state', 'not in', OUTGOING)])
        for record in connections:
            if record.nc_link_state == 'draining':
                started = record.nc_route_event_ids.filtered(lambda event: event.action == 'drain')[:1].at
                found['drain'] = int(bool(started) and now - started >= DRAIN_LATE)
            elif record.nc_link_state == 'retired' and record.nc_followed_count and (
                    record.nc_health_ids.failure_kind in ('authentication', 'configuration')
                    or not record.adapter or not contract.find(record.adapter)):
                found['old_access'] = found.get('old_access', 0) + record.nc_followed_count
        return found

    @api.model
    def _nc_access_findings(self, provider, found, now):
        health = provider.nc_health_ids
        if health.failure_kind in HEALTH_KINDS and (
                health.failure_kind != 'connectivity' or now - health.failing_since >= CONNECTIVITY_AFTER):
            found.setdefault(health.failure_kind, 1)
        if 'inbound' in provider._nc_capabilities():
            # from the last check that WORKED (or since it was set up), with room for one that failed
            since = provider.nc_inbound_polled_at or provider.create_date
            since = max(since, provider.nc_live_confirmed_at or since)
            if now - since > max(INBOUND_LATE, timedelta(minutes=4 * provider.nc_poll_inbound_minutes)):
                found['sync_overdue'] = 1
        found['jobs_stale'] = self._nc_stale_crons()

    @api.model
    def _nc_stale_crons(self):
        """How many of the two schedules did not run lately."""
        limit, stale = fields.Datetime.now() - CRON_LATE, 0
        for xmlid in CRONS:
            cron = self.env.ref('ncollection_uae_einvoicing.%s' % xmlid, raise_if_not_found=False).sudo()
            stale += not cron or not cron.active or (cron.lastcall or cron.create_date) < limit
        return stale

    # ------------------------------------------------------------------ the check
    @api.model
    def _nc_companies(self):
        """Every company that uses e-invoicing, or did: what was sent is still watched after it is switched off."""
        return (self.env['ncollection.einvoice.config'].sudo().search([('enabled', '=', True)]).company_id
                | self.env['ncollection.einvoice.provider'].sudo().search([('adapter', '!=', False)]).company_id
                | self.sudo().search([('state', '!=', 'resolved')]).company_id)

    @api.model
    def _nc_check(self, companies=None):
        """Open, update and resolve. Safe to run at any time, also twice at once."""
        now = fields.Datetime.now()
        for company in self._nc_companies() if companies is None else companies:
            found = self._nc_findings(company)
            live = {alert.kind: alert for alert in self.sudo().search(
                [('company_id', '=', company.id), ('state', '!=', 'resolved')])}
            for kind, number in found.items():
                if kind in live:
                    live[kind].write({'record_count': number, 'last_seen_at': now})
                    continue
                try:
                    with self.env.cr.savepoint():
                        alert = self.sudo().create({
                            'company_id': company.id, 'kind': kind, 'severity': SEVERITY[kind],
                            'record_count': number, 'first_seen_at': now, 'last_seen_at': now})
                except psycopg2.errors.UniqueViolation:
                    continue  # another check opened it a moment ago
                alert._nc_tell()
            for kind, alert in live.items():
                if kind not in found:
                    alert.activity_ids.unlink()
                    alert.write({'state': 'resolved', 'resolved_at': now})

    def _nc_tell(self):
        """A to-do for the person responsible, once per alert. No e-mail, and no detail in it."""
        for alert in self:
            user = self.env['ncollection.einvoice.config'].sudo().search(
                [('company_id', '=', alert.company_id.id)], limit=1).alert_user_id
            if user and user.active:
                alert.with_context(mail_activity_quick_update=True, lang=user.lang).activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id,
                    summary=dict(alert.with_context(lang=user.lang)._fields['kind']._description_selection(
                        alert.with_context(lang=user.lang).env))[alert.kind])

    @api.model
    def _nc_check_each(self):
        """Every company by itself. Returns how many could not be checked."""
        failed = 0
        for company in self._nc_companies():
            try:
                with self.env.cr.savepoint():
                    self._nc_check(company)
            except Exception:  # noqa: BLE001 - one company's data must not stop the monitoring of the others
                _logger.exception('E-invoicing monitor: the check of company %s failed', company.id)
                failed += 1
        return failed

    @api.model
    def _nc_cron_check(self):
        self._nc_check_each()
        self.env['ir.config_parameter'].sudo().set_param(
            'ncollection_uae_einvoicing.monitor_ran_at', fields.Datetime.to_string(fields.Datetime.now()))

    @api.autovacuum
    def _gc_alerts(self):
        limit = fields.Datetime.now() - timedelta(days=HISTORY_DAYS)
        self.sudo().search([('state', '=', 'resolved'), ('resolved_at', '<', limit)], limit=10000).unlink()

    # ------------------------------------------------------------------ the reader's actions
    def action_acknowledge(self):
        if not self.env.user.has_group('ncollection_uae_einvoicing.group_einvoice_user'):
            raise UserError(self.env._("Only an e-invoicing user can take over an alert."))
        self.check_access('read')
        self.sudo().filtered(lambda alert: alert.state == 'open').write(
            {'state': 'acknowledged', 'acknowledged_by': self.env.uid})
        return True

    def action_open_records(self):
        """The records behind the number, under the reader's own rights; settings problems open the settings."""
        self.ensure_one()
        self.check_access('read')
        model, domain = self._nc_domains(self.company_id).get(self.kind, (None, None))
        title = dict(self._fields['kind']._description_selection(self.env))[self.kind]
        if model == SUB:
            ids = self.env[SUB].sudo().search(domain).einvoice_id.ids
            model, domain = E, [('id', 'in', ids)]
        if self.kind == 'inbound_missing' or model is None and self.kind != 'tax_mapping':
            model, domain = 'ncollection.einvoice.provider', [('company_id', '=', self.company_id.id)]
        elif self.kind == 'tax_mapping':
            model, domain = 'ncollection.einvoice.tax.map', [('company_id', '=', self.company_id.id)]
        elif model == 'queue.job' and not self.env['queue.job'].has_access('read'):
            raise UserError(self.env._("The jobs are visible to the system operator. Tell them about this alert."))
        return {'type': 'ir.actions.act_window', 'name': title, 'res_model': model, 'view_mode': 'list,form',
                'domain': list(domain), 'context': {'create': False}}


class EInvoiceMonitor(models.TransientModel):
    """The dashboard of one company: checked at the moment it is opened."""
    _name = 'ncollection.einvoice.monitor'
    _description = 'UAE e-invoicing monitoring'

    company_id = fields.Many2one('res.company', required=True, readonly=True)
    alert_ids = fields.Many2many('ncollection.einvoice.alert', compute='_compute_figures', string='Alerts')
    critical_count = fields.Integer(string='Act now', compute='_compute_figures')
    warning_count = fields.Integer(string='Look into it', compute='_compute_figures')
    waiting_count = fields.Integer(string='Waiting to be sent', compute='_compute_figures')
    followed_count = fields.Integer(string='Sent, answer still open', compute='_compute_figures')
    fta_waiting_count = fields.Integer(string='Waiting for the FTA answer', compute='_compute_figures')
    fta_oldest_at = fields.Datetime(string='Oldest one sent on', compute='_compute_figures')
    status_synced_at = fields.Datetime(string='Sent e-invoices last checked', compute='_compute_figures')
    mode = fields.Selection(MODES, compute='_compute_figures')
    sent_count = fields.Integer(string='Accepted by the provider, last 7 days', compute='_compute_figures')
    received_count = fields.Integer(string='Received, last 7 days', compute='_compute_figures')
    provider_name = fields.Char(string='Service provider', compute='_compute_figures')
    is_live = fields.Boolean(compute='_compute_figures')
    live_ok = fields.Boolean(string='Production confirmed', compute='_compute_figures')
    webhooks = fields.Boolean(string='Webhooks', compute='_compute_figures')
    last_answer_at = fields.Datetime(string='Last answer of the provider', compute='_compute_figures')
    last_sync_at = fields.Datetime(string='Received e-invoices last checked', compute='_compute_figures')
    next_sync_at = fields.Datetime(string='Next check', compute='_compute_figures')
    problem = fields.Selection(FAILURE_KINDS, compute='_compute_figures')
    hold_until = fields.Datetime(string='Asked again at', compute='_compute_figures')
    monitor_ran_at = fields.Datetime(string='Last scheduled check', compute='_compute_figures')
    monitor_late = fields.Boolean(compute='_compute_figures')

    @api.depends('company_id')
    def _compute_figures(self):
        ran = fields.Datetime.to_datetime(self.env['ir.config_parameter'].sudo().get_param(
            'ncollection_uae_einvoicing.monitor_ran_at') or False)
        now = fields.Datetime.now()
        foreign = self.filtered(lambda monitor: monitor.company_id not in self.env.companies)
        foreign.update(dict.fromkeys(FIGURES, False))  # the figures are read as superuser: own companies only
        for monitor in self - foreign:
            mine = Domain('company_id', '=', monitor.company_id.id)
            provider = self.env['ncollection.einvoice.provider'].sudo()._nc_outgoing(monitor.company_id)
            Sub, Inbound = self.env[SUB].sudo(), self.env[INBOUND].sudo()
            alerts = self.env['ncollection.einvoice.alert'].search(mine & Domain('state', '!=', 'resolved'))
            fta = mine & Domain('state', '=', 'done') & Domain('einvoice_id.superseded_by_id', '=', False) & Domain(
                'einvoice_id.submission_state', '=', 'asp_accepted') & Domain('einvoice_id.fta_state', 'in', FTA_OPEN)
            monitor.update({
                'mode': self.env['ncollection.einvoice.provider']._nc_modes(monitor.company_id)[monitor.company_id],
                'fta_waiting_count': Sub.search_count(fta),
                'fta_oldest_at': Sub.search(fta, order='last_attempt_at', limit=1).last_attempt_at,
                'status_synced_at': Sub.search(mine & Domain('last_synced_at', '!=', False),
                                               order='last_synced_at desc', limit=1).last_synced_at,
                'alert_ids': alerts,
                'critical_count': len(alerts.filtered(lambda alert: alert.severity == 'critical')),
                'warning_count': len(alerts.filtered(lambda alert: alert.severity == 'warning')),
                'waiting_count': Sub.search_count(mine & Domain('state', 'in', ('queued', 'in_flight', 'retry_wait'))),
                'followed_count': Sub.search_count(
                    mine & Domain('state', '=', 'done') & Domain('next_poll_at', '!=', False)),
                'sent_count': Sub.search_count(
                    mine & Domain('state', '=', 'done') & Domain('last_attempt_at', '>=', now - RECENT)),
                'received_count': Inbound.search_count(mine & Domain('create_date', '>=', now - RECENT)),
                'provider_name': provider.name, 'is_live': provider.nc_is_live, 'live_ok': provider.nc_live_ok,
                'webhooks': provider.nc_webhook_enabled, 'last_answer_at': provider.nc_last_answer_at,
                'last_sync_at': provider.nc_inbound_polled_at, 'next_sync_at': provider.nc_inbound_next_at,
                'problem': provider.nc_failure_kind, 'hold_until': provider.nc_hold_until,
                'monitor_ran_at': ran, 'monitor_late': not ran or now - ran > CRON_LATE,
            })

    @api.model
    def action_open(self):
        if not self.env.user.has_group('ncollection_uae_einvoicing.group_einvoice_user'):
            raise UserError(self.env._("Only an e-invoicing user can open the monitoring."))
        company = self.env.company
        self.env['ncollection.einvoice.alert']._nc_check(company)
        monitor = self.create({'company_id': company.id})
        return {'type': 'ir.actions.act_window', 'name': self.env._("Monitoring"), 'res_model': self._name,
                'res_id': monitor.id, 'view_mode': 'form', 'target': 'main'}

    def action_refresh(self):
        return self.with_company(self.company_id).action_open()


class EInvoiceConfigAlerts(models.Model):
    _inherit = 'ncollection.einvoice.config'

    alert_user_id = fields.Many2one(
        'res.users', string='Responsible for alerts', domain="[('share', '=', False)]",
        help="Gets a to-do for every new alert of this company. No e-mail is sent.")


FIGURES = [name for name, field in vars(EInvoiceMonitor).items()
           if isinstance(field, fields.Field) and field.compute == '_compute_figures']


class AdminService(models.AbstractModel):
    """The platform's view (the alerts are renewed first): numbers by kind, never a company, document,
    party, amount or message."""
    _inherit = 'ncollection.admin.service'

    @api.model
    def _nc_service_keys(self):
        return dict(super()._nc_service_keys(), einvoice_health={'actor'})

    @api.model
    def einvoice_health(self, vals):
        env = self._service_only('einvoice_health', vals)
        Alert = env['ncollection.einvoice.alert']
        failed = Alert._nc_check_each()
        alerts = {}
        for alert in Alert.search([('state', '!=', 'resolved')]):
            row = alerts.setdefault(alert.kind, {'kind': alert.kind, 'severity': alert.severity, 'count': 0,
                                                 'companies': 0, 'since': alert.first_seen_at})
            row['count'] += alert.record_count
            row['companies'] += 1
            row['since'] = min(row['since'], alert.first_seen_at)
        providers = env['ncollection.einvoice.provider'].search(
            [('adapter', '!=', False), ('nc_link_state', 'in', OUTGOING)])
        checks = [provider.nc_inbound_polled_at for provider in providers if provider._nc_ready()]
        return {
            'alerts': [dict(row, since=fields.Datetime.to_string(row['since'])) for row in alerts.values()],
            'failed_checks': failed, 'providers': len(providers),
            'live': sum(p.nc_is_live and p.nc_live_ok for p in providers),
            'webhooks': len(providers.filtered('nc_webhook_enabled')),
            # the company that waits longest speaks for the workspace
            'oldest_sync': fields.Datetime.to_string(min(checks)) if checks and all(checks) else False,
            'monitor_ran_at': env['ir.config_parameter'].get_param(
                'ncollection_uae_einvoicing.monitor_ran_at') or False,
        }
