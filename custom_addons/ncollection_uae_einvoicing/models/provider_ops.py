# -*- coding: utf-8 -*-
"""How a company's provider is OPERATED: how often it is asked, whether its webhooks are listened to, and whether real
documents may leave.

* **Polling is the operating mode.** It is on for every provider and needs no public address. Two intervals and a
  request limit are settings of the company; what the ASP's contract allows is not known to this code.
* **Webhooks are off** until a member of ``group_einvoice_operator`` switches them on, provider by provider. An
  unsigned webhook is a reason to look, never a proof, and a shared account's webhook announces every customer's
  documents.
* **Real documents need a confirmation.** An environment other than a sandbox does nothing until the same group
  confirmed it for this very company, TIN, provider, environment and account. Any of them changing ends it. What was
  already sent is still followed."""

from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from ..lib import backoff
from ..lib.routing_policy import scope_of
from .guards import without_unsafe_defaults

OPERATOR = 'ncollection_uae_einvoicing.group_einvoice_operator'
MANAGER = 'ncollection_uae_einvoicing.group_einvoice_manager'
ENGINE_FIELDS = {'nc_webhook_enabled', 'nc_live_key', 'nc_live_confirmed_at', 'nc_live_confirmed_by'}
MAX_POLL_BATCH = 200
CRON_MINUTES = 5


class EInvoiceProviderOperation(models.Model):
    _inherit = 'ncollection.einvoice.provider'

    nc_poll_status_minutes = fields.Integer(
        string='Check sent documents every (minutes)', default=15, required=True,
        help="For the first day after a document was accepted; then every 2 hours for a week, once a day until day "
        "45 and once a week until day 90. At least 5 minutes.")
    nc_poll_inbound_minutes = fields.Integer(
        string='Check received documents every (minutes)', default=15, required=True, help="At least 5 minutes.")
    nc_calls_per_minute = fields.Integer(
        string='Requests per minute (at most)',
        help="The limit agreed with the provider, or a lower one. 0: no limit is set here; the provider's own "
        "refusals (too many requests) are respected in any case.")
    nc_webhook_enabled = fields.Boolean(string='Webhooks', readonly=True, copy=False)

    nc_is_live = fields.Boolean(string='Real documents', compute='_compute_nc_live')
    nc_live_ok = fields.Boolean(string='Production confirmed', compute='_compute_nc_live')
    nc_live_key = fields.Char(readonly=True, copy=False)
    nc_live_confirmed_at = fields.Datetime(string='Confirmed on', readonly=True, copy=False)
    nc_live_confirmed_by = fields.Many2one('res.users', string='Confirmed by', readonly=True, copy=False)

    nc_health_ids = fields.One2many('ncollection.einvoice.health', 'provider_id', readonly=True)
    nc_last_answer_at = fields.Datetime(related='nc_health_ids.last_success_at', string='Last answer')
    nc_failure_kind = fields.Selection(related='nc_health_ids.failure_kind', string='Problem')
    nc_hold_until = fields.Datetime(related='nc_health_ids.hold_until', string='Asked again at')

    @api.constrains('nc_poll_status_minutes', 'nc_poll_inbound_minutes', 'nc_calls_per_minute')
    def _check_nc_polling(self):
        for provider in self:
            if not all(5 <= minutes <= 1440
                       for minutes in (provider.nc_poll_status_minutes, provider.nc_poll_inbound_minutes)):
                raise ValidationError(self.env._("A check runs every 5 minutes at most and once a day at least."))
            if not 0 <= provider.nc_calls_per_minute <= 6000:
                raise ValidationError(self.env._("The request limit is between 0 (none) and 6000 per minute."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            if any(ENGINE_FIELDS & set(vals) for vals in vals_list):
                raise UserError(self.env._("Webhooks and production are switched on by their own actions."))
            self = without_unsafe_defaults(self, {
                'name', 'company_id', 'adapter', 'nc_poll_status_minutes', 'nc_poll_inbound_minutes',
                'nc_calls_per_minute'})
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and ENGINE_FIELDS & set(vals):
            raise UserError(self.env._("Webhooks and production are switched on by their own actions."))
        result = super().write(vals)
        if 'nc_poll_inbound_minutes' in vals:
            self.sudo().write({'nc_inbound_next_at': False})
        return result

    # ------------------------------------------------------------------ polling
    def _nc_status_interval(self, age, key):
        """How long until a document accepted ``age`` ago is asked about again; None once the schedule has ended."""
        from .transport import POLL_SCHEDULE
        mine = timedelta(minutes=self.nc_poll_status_minutes)
        every = next((max(step, mine) for until, step in POLL_SCHEDULE if age < until), None)
        return every and timedelta(seconds=backoff.spread(
            every.total_seconds(), key, fields.Datetime.now().timestamp()))

    def _nc_poll_batch(self):
        """How many status reads one run of the cron may queue. A read is two requests; with a limit, half of it is
        left for sending and receiving."""
        self.ensure_one()
        if not self.nc_calls_per_minute:
            return MAX_POLL_BATCH
        return max(1, min(MAX_POLL_BATCH, self.nc_calls_per_minute * CRON_MINUTES // 4))

    # ------------------------------------------------------------------ webhooks
    def _nc_require_operator(self):
        if not (self.env.su or self.env.user.has_group(OPERATOR)):
            raise AccessError(self.env._("Only an e-invoicing activation administrator can do this."))
        self.check_access('read')

    def action_nc_webhook_on(self):
        self._nc_require_operator()
        self.sudo().write({'nc_webhook_enabled': True})
        return True

    def action_nc_webhook_off(self):
        if not self.env.user.has_group(MANAGER):  # the safe direction: a manager may close it too
            self._nc_require_operator()
        self.check_access('read')
        self.sudo().write({'nc_webhook_enabled': False})
        return True

    # ------------------------------------------------------------------ real documents
    def _nc_live_identity(self):
        """What a confirmation is about. An adapter adds what else decides in whose name documents leave."""
        self.ensure_one()
        company = self.company_id
        return [self._nc_environment(), str(company.id), company.partner_id.nc_tin or '', self.env.cr.dbname,
                self.env['ir.config_parameter'].sudo().get_param('database.uuid') or '']  # a copy confirms again

    @api.depends_context('uid')
    @api.depends('adapter', 'company_id.partner_id.nc_tin', 'nc_live_key')
    def _compute_nc_live(self):
        for provider in self:
            environment = provider._nc_environment()
            # an adapter that reaches a real network names its environment '<adapter>:<environment>' (the contract)
            provider.nc_is_live = ':' in environment and not provider._nc_is_test()
            key = provider.sudo().nc_live_key
            provider.nc_live_ok = not provider.nc_is_live or bool(key) and key == '|'.join(
                provider.sudo()._nc_live_identity())

    def _nc_require_live(self):
        for provider in self:
            if not provider.nc_live_ok:
                raise UserError(self.env._(
                    "Production is not confirmed for %s. An e-invoicing activation administrator confirms it on the "
                    "service provider; until then nothing is sent or received.", provider.company_id.name))

    def _nc_ready(self):
        """May work nobody clicked talk to the provider for this company?"""
        self.ensure_one()
        return (self._nc_listens() and self.nc_live_ok
                and self.env['ncollection.einvoice']._nc_switched_on(self.company_id))

    def _nc_live_problems(self):
        """What still stands between this company and real documents, as sentences. An adapter adds its own."""
        self.ensure_one()
        problems, company = [], self.company_id
        config = self.env['ncollection.einvoice.config'].sudo().search([('company_id', '=', company.id)], limit=1)
        if not self.env['ncollection.einvoice']._nc_licensed():
            problems.append(self.env._("UAE e-invoicing is not part of this workspace's subscription."))
        if not config.enabled:
            problems.append(self.env._("E-invoicing is switched off in the company's settings."))
        if config.unmapped_sale_tax_ids:
            problems.append(self.env._("Some sales taxes have no VAT category in the tax mapping."))
        if not company.partner_id.nc_tin:
            problems.append(self.env._("The company has no TIN."))
        if not self._nc_is_checked():
            problems.append(self.env._("The connection to the provider was not verified."))
        if self.nc_generation and scope_of(self._nc_environment()) == 'production' and not self._nc_appointed():
            # taken over from the earlier version, which did not ask for it
            problems.append(self.env._(
                "Record the company's appointment of this provider: reference, date and evidence."))
        return problems

    def action_nc_live_open(self):
        self.ensure_one()
        self._nc_require_operator()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Confirm production"),
                'res_model': 'ncollection.einvoice.live.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_provider_id': self.id}}

    def _nc_live_confirm(self):
        self.ensure_one()
        self._nc_require_operator()
        problems = self._nc_live_problems()
        if not self.nc_is_live or problems:
            raise UserError('\n'.join(problems) or self.env._("This provider is not set to production."))
        self.sudo().write({'nc_live_key': '|'.join(self._nc_live_identity()),
                           'nc_live_confirmed_at': fields.Datetime.now(), 'nc_live_confirmed_by': self.env.uid})

    def action_nc_live_stop(self):
        """Nothing new is sent or received; what was already sent is still followed."""
        if not self.env.user.has_group(MANAGER):
            self._nc_require_operator()
        self.check_access('read')
        self.sudo().write({'nc_live_key': False, 'nc_live_confirmed_at': False, 'nc_live_confirmed_by': False})
        return True
