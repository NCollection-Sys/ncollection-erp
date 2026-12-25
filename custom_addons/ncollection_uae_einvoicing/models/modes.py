# -*- coding: utf-8 -*-
"""What this company's e-invoicing does right now, in three words a business owner understands, and how long the tax
authority's answer to a document is outstanding.

The mode is READ from what decides it (the switch, the provider's environment, the confirmation of production); it is
not a setting of its own, so the label can never say something the engine does not do."""

from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain

DISABLED, SANDBOX, UNCONFIRMED, PRODUCTION = 'disabled', 'sandbox', 'unconfirmed', 'production'
MODES = [(DISABLED, 'Disabled'), (SANDBOX, 'Sandbox Mode'), (UNCONFIRMED, 'Production, not confirmed'),
         (PRODUCTION, 'Production Mode')]
FTA_OPEN = ('pending', 'tdd_available')
FTA_WARN_HOURS, FTA_LATE_HOURS = 24, 72


class EInvoiceProviderMode(models.Model):
    _inherit = 'ncollection.einvoice.provider'

    nc_mode = fields.Selection(MODES, string='Mode', compute='_compute_nc_mode')
    nc_transport = fields.Selection(
        [('polling', 'Regular checks'), ('webhooks', 'Regular checks and webhooks')], string='Transport method',
        compute='_compute_nc_mode')
    nc_open_alerts = fields.Integer(string='Open alerts', compute='_compute_nc_open_alerts')
    nc_status_synced_at = fields.Datetime(string='Sent e-invoices last checked', compute='_compute_nc_open_alerts')

    @api.depends('adapter', 'nc_webhook_enabled', 'nc_live_ok', 'nc_is_live')
    def _compute_nc_mode(self):
        for provider in self:
            provider.nc_mode = provider._nc_mode()
            provider.nc_transport = provider.adapter and (
                'webhooks' if provider.nc_webhook_enabled else 'polling')

    def _nc_mode(self):
        """What this connection does or would do. No provider, or the switch off: disabled."""
        if (not self.adapter or self.nc_link_state in ('archived', 'quarantined')
                or not self.env['ncollection.einvoice']._nc_switched_on(self.company_id)):
            return DISABLED
        if not self.nc_is_live:
            return SANDBOX
        return PRODUCTION if self.nc_live_ok else UNCONFIRMED

    @api.model
    def _nc_modes(self, companies):
        """``{company: mode}``. The mode alone is no secret; the provider record is read as superuser for it."""
        providers = {provider.company_id: provider for provider in self._nc_outgoing(companies)}
        return {company: providers[company]._nc_mode() if company in providers else DISABLED for company in companies}

    def _compute_nc_open_alerts(self):
        for provider in self:
            mine = Domain('company_id', '=', provider.company_id.id)
            provider.nc_open_alerts = self.env['ncollection.einvoice.alert'].search_count(
                mine & Domain('state', '!=', 'resolved'))
            provider.nc_status_synced_at = self.env['ncollection.einvoice.submission'].search(
                mine & Domain('provider_id', '=', provider.id) & Domain('last_synced_at', '!=', False),
                order='last_synced_at desc', limit=1).last_synced_at

    def action_nc_monitoring(self):
        return self.env['ncollection.einvoice.monitor'].with_company(self.company_id).action_open()


class EInvoiceConfigMode(models.Model):
    _inherit = 'ncollection.einvoice.config'

    mode = fields.Selection(MODES, compute='_compute_mode')
    fta_warn_hours = fields.Integer(
        string='Warn when the FTA answer is missing after (hours)', default=FTA_WARN_HOURS, required=True,
        help="Counted from the moment the provider accepted the e-invoice. The tax authority publishes no time limit "
        "for its answer that this project knows of: choose what your provider agrees to.")
    fta_late_hours = fields.Integer(
        string='Escalate after (hours)', default=FTA_LATE_HOURS, required=True,
        help="From then on it is shown under Act now.")

    @api.depends('company_id', 'enabled')
    def _compute_mode(self):
        modes = self.env['ncollection.einvoice.provider']._nc_modes(self.company_id)
        for config in self:
            config.mode = modes.get(config.company_id, DISABLED)

    @api.constrains('fta_warn_hours', 'fta_late_hours')
    def _check_fta_hours(self):
        for config in self:
            if not 1 <= config.fta_warn_hours <= config.fta_late_hours <= 1440:
                raise ValidationError(self.env._(
                    "The FTA answer: warn after at least 1 hour, escalate not before that, and within 60 days."))

    @api.model
    def _nc_fta_limits(self, company):
        """How long an answer may take before it is reported, and before it is urgent."""
        config = self.sudo().search([('company_id', '=', company.id)], limit=1)
        return (timedelta(hours=config.fta_warn_hours or FTA_WARN_HOURS),
                timedelta(hours=config.fta_late_hours or FTA_LATE_HOURS))


class EInvoiceMode(models.Model):
    _inherit = 'ncollection.einvoice'

    mode = fields.Selection(MODES, compute='_compute_mode')
    transport_synced_at = fields.Datetime(related='current_submission_id.last_synced_at',
                                          string='Status last read')
    fta_waiting_since = fields.Datetime(string='FTA answer awaited since', compute='_compute_fta_wait')
    fta_evidence = fields.Boolean(compute='_compute_fta_evidence', help="The provider tells what the tax authority "
                                  "answered.")
    fta_wait_level = fields.Selection(
        [('waiting', 'Waiting'), ('late', 'Longer than expected'), ('overdue', 'Much too long')],
        string='FTA answer', compute='_compute_fta_wait')
    buyer_trn_ownership = fields.Char(compute='_compute_buyer_trn_ownership')

    @api.depends('buyer_trn', 'move_id')
    def _compute_buyer_trn_ownership(self):
        """Of the number in the DOCUMENT: the contact may have another one by now."""
        for record in self:
            buyer = record.move_id.commercial_partner_id
            record.buyer_trn_ownership = buyer._nc_trn_checked({buyer: record.buyer_trn}).get(buyer)

    @api.depends('company_id', 'current_submission_id.environment')
    def _compute_mode(self):
        """Where this document went; before it is sent, where it would go."""
        modes = self.env['ncollection.einvoice.provider']._nc_modes(self.company_id)
        for record in self:
            sent_to = record.sudo().current_submission_id.environment
            record.mode = modes.get(record.company_id, DISABLED) if not sent_to else (
                SANDBOX if sent_to.endswith(':sandbox') or ':' not in sent_to else PRODUCTION)

    @api.depends('current_submission_id.provider_id', 'fta_state')
    def _compute_fta_evidence(self):
        for record in self:
            provider = record.sudo().current_submission_id.provider_id
            record.fta_evidence = (not provider or record.fta_state not in FTA_OPEN
                                   or 'tax_evidence' in provider._nc_capabilities())

    @api.depends('fta_state', 'mls_state', 'submission_state', 'superseded_by_id',
                 'current_submission_id.last_attempt_at')
    def _compute_fta_wait(self):
        limits = {company: self.env['ncollection.einvoice.config']._nc_fta_limits(company)
                  for company in self.company_id}
        now = fields.Datetime.now()
        for record in self:
            since = record.sudo().current_submission_id.last_attempt_at
            waits = (record.submission_state == 'asp_accepted' and record.fta_state in FTA_OPEN and since
                     and not record.superseded_by_id and record.fta_evidence)
            record.fta_waiting_since = waits and since
            if not waits:
                record.fta_wait_level = False
                continue
            warn, late = limits[record.company_id]
            record.fta_wait_level = ('overdue' if now - since >= late else
                                     'late' if now - since >= warn else 'waiting')


class AccountMoveMode(models.Model):
    _inherit = 'account.move'

    nc_einvoice_mode = fields.Selection(MODES, string='E-Invoicing Mode', compute='_compute_nc_einvoice_mode',
                                        groups='ncollection_uae_einvoicing.group_einvoice_user')

    @api.depends('company_id')
    def _compute_nc_einvoice_mode(self):
        """Shown on the invoice itself, so nobody mistakes a test for the real thing before the first click."""
        modes = self.env['ncollection.einvoice.provider']._nc_modes(self.company_id)
        for move in self:
            move.nc_einvoice_mode = modes.get(move.company_id, DISABLED)
