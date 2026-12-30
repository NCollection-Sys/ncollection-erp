# -*- coding: utf-8 -*-
"""The AI assistant's monthly allowance per company, decided here and enforced in the tenant.

  platform default   Settings > AI Assistant: dollars per month, for every company with the assistant
  own limit          on the tenant form: more or less than the default for this one company (0 stops it)
  demo answers only  on the tenant form: this company's data never goes to a real provider

Pushed over config-sync under ``nc_ai_policy`` to a tenant whose plan or own modules carry the assistant and whose
code said it accepts the key. What the company used comes back on the answer of the same call, as numbers: no
question, answer or record of the tenant is read. The provider's key is not here: it is on the server, with the
gateway (docs/markdown/AI_ASSISTANT.md)."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .tenant_admin import _PLATFORM_GROUP

MODULE = 'ncollection_ai'
DEFAULT_PARAM = 'ncollection_saas.ai_default_limit_usd'
DEFAULT_LIMIT_USD = 5.0
MAX_LIMIT_USD = 10000.0      # a slip of the keyboard, not a budget
_POLICY_FIELDS = {'nc_ai_own_limit', 'nc_ai_limit_usd', 'nc_ai_demo_only'}


def _figure(value, most):
    """A figure from another database: a sane number, or 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < most:
        return 0
    return value


class Tenant(models.Model):
    _inherit = 'ncollection.tenant'

    config_sync_accepts_ai_policy = fields.Boolean(
        string='Accepts Pushed AI Allowance', readonly=True, copy=False,
        help="Set from the tenant's own sync RESPONSE (accepts_ai_policy).")
    nc_ai_own_limit = fields.Boolean(
        string='Its Own AI Limit', copy=False, groups=_PLATFORM_GROUP,
        help="Give this company more or less than the platform's default.")
    nc_ai_limit_usd = fields.Float(
        string='Own AI Limit per Month (USD)', digits=(16, 2), copy=False, groups=_PLATFORM_GROUP,
        help="0 stops the assistant for this company.")
    nc_ai_demo_only = fields.Boolean(
        string='Demo Answers Only', copy=False, groups=_PLATFORM_GROUP,
        help="Questions of this company, and the figures needed to answer them, are never sent to a real AI provider.")
    nc_ai_effective_limit_usd = fields.Float(
        string='AI Limit per Month (USD)', digits=(16, 2), compute='_compute_nc_ai', groups=_PLATFORM_GROUP)
    nc_ai_entitled = fields.Boolean(
        string='Has the AI Assistant', compute='_compute_nc_ai', groups=_PLATFORM_GROUP)
    nc_ai_used_percent = fields.Float(string='Used (%)', compute='_compute_nc_ai', groups=_PLATFORM_GROUP)
    nc_ai_month = fields.Char(string='AI Month', readonly=True, copy=False, groups=_PLATFORM_GROUP)
    nc_ai_used_usd = fields.Float(
        string='AI Used This Month (USD)', digits=(16, 4), readonly=True, copy=False, groups=_PLATFORM_GROUP)
    nc_ai_requests = fields.Integer(string='Calls to the Model', readonly=True, copy=False, groups=_PLATFORM_GROUP)
    nc_ai_read_at = fields.Datetime(string='AI Usage Read On', readonly=True, copy=False, groups=_PLATFORM_GROUP)

    @api.model
    def _nc_ai_default_limit(self):
        raw = self.env['ir.config_parameter'].sudo().get_param(DEFAULT_PARAM)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return DEFAULT_LIMIT_USD
        return value if 0 < value <= MAX_LIMIT_USD else DEFAULT_LIMIT_USD

    @api.depends('nc_ai_own_limit', 'nc_ai_limit_usd', 'nc_ai_used_usd', 'plan_id.allowed_module_names',
                 'module_override_ids.active', 'module_override_ids.mode', 'module_override_ids.module_name')
    def _compute_nc_ai(self):
        default = self._nc_ai_default_limit()
        for tenant in self:
            limit = tenant.nc_ai_limit_usd if tenant.nc_ai_own_limit else default
            tenant.nc_ai_effective_limit_usd = limit
            tenant.nc_ai_entitled = MODULE in tenant._nc_effective_module_list()
            tenant.nc_ai_used_percent = min(100.0, 100.0 * tenant.nc_ai_used_usd / limit) if limit > 0 else 100.0

    @api.constrains('nc_ai_own_limit', 'nc_ai_limit_usd')
    def _check_nc_ai_limit(self):
        for tenant in self:
            if not 0 <= tenant.nc_ai_limit_usd <= MAX_LIMIT_USD:
                raise ValidationError(self.env._(
                    "The AI limit is between 0 and %s dollars per month.", int(MAX_LIMIT_USD)))

    def _nc_ai_text(self):
        self.ensure_one()
        limit = self.env._("%.2f USD per month", self.nc_ai_effective_limit_usd)
        return self.env._("%s, demo answers only", limit) if self.nc_ai_demo_only else limit

    def write(self, vals):
        if not _POLICY_FIELDS & set(vals):
            return super().write(vals)
        before = {tenant.id: tenant._nc_ai_text() for tenant in self}
        result = super().write(vals)
        for tenant in self:
            after = tenant._nc_ai_text()
            if after != before[tenant.id]:
                tenant.message_post(body=self.env._("AI assistant: %(old)s -> %(new)s", old=before[tenant.id],
                                                    new=after),
                                    author_id=self.env.user.partner_id.id, subtype_xmlid='mail.mt_note')
        self._nc_ai_resync()
        return result

    def _nc_ai_resync(self):
        self.filtered(lambda t: t.database_status == 'ready' and t.database_name
                      and MODULE in t._nc_effective_module_list())._config_sync_enqueue()

    # ------------------------------------------------------------ the push, and what comes back
    def _config_sync_vals(self):
        vals = super()._config_sync_vals()
        tenant = self.sudo()
        if tenant.config_sync_accepts_ai_policy and MODULE in tenant._nc_effective_module_list():
            vals['nc_ai_policy'] = {'limit_usd': tenant.nc_ai_effective_limit_usd,
                                    'external': not tenant.nc_ai_demo_only}
        return vals

    def _record_sync_capabilities(self, payload):
        result = super()._record_sync_capabilities(payload)
        payload = payload if isinstance(payload, dict) else {}
        accepts = bool(payload.get('accepts_ai_policy'))
        vals = {} if accepts == self.config_sync_accepts_ai_policy else {'config_sync_accepts_ai_policy': accepts}
        usage = payload.get('ai_usage')
        if accepts and isinstance(usage, dict):
            vals.update(nc_ai_month=str(usage.get('month') or '')[:7], nc_ai_read_at=fields.Datetime.now(),
                        nc_ai_used_usd=_figure(usage.get('cost_usd'), 10 ** 7),
                        nc_ai_requests=int(_figure(usage.get('requests'), 10 ** 9)))
        if vals:
            self.sudo().write(vals)
        return result

    def sync_workspace_config(self):
        """A company that just received the assistant says so on this push: its allowance follows at once, and not at
        the next reconciliation. Only on that change, so never a loop."""
        before = {tenant.id: tenant.config_sync_accepts_ai_policy for tenant in self}
        result = super().sync_workspace_config()
        for tenant in self:
            if not before[tenant.id] and tenant.config_sync_accepts_ai_policy \
                    and tenant.database_status == 'ready' and tenant.database_name:
                tenant._config_sync_push(tenant.database_name, tenant._config_sync_vals())
        return result

    def _config_sync_record(self, state, error=None):
        # As for the other optional keys: after a failure the next push is the payload known to work.
        if state != 'ok':
            self.filtered('config_sync_accepts_ai_policy').sudo().write({'config_sync_accepts_ai_policy': False})
        return super()._config_sync_record(state, error=error)

    @api.model
    def _cron_ai_usage(self):
        """Every hour the companies with the assistant are synchronised, which brings their figures."""
        self.sudo().search([('database_status', '=', 'ready'), ('database_name', '!=', False)])._nc_ai_resync()

    def action_nc_ai_read(self):
        """The figures now: one push, one answer."""
        self.check_access('write')
        self.filtered('nc_ai_entitled').sync_workspace_config()
        return True


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    nc_ai_default_limit_usd = fields.Float(
        string='AI Limit per Company (USD per month)', digits=(16, 2), config_parameter=DEFAULT_PARAM,
        default=DEFAULT_LIMIT_USD,
        help="For every company with the AI assistant that has no limit of its own.")

    @api.constrains('nc_ai_default_limit_usd')
    def _check_nc_ai_default_limit(self):
        for record in self:
            if not 0 < record.nc_ai_default_limit_usd <= MAX_LIMIT_USD:
                raise ValidationError(self.env._(
                    "The default AI limit is between 0 and %s dollars per month. To stop one company, give it its own "
                    "limit of 0.", int(MAX_LIMIT_USD)))

    def set_values(self):
        tenants = self.env['ncollection.tenant']
        before = tenants._nc_ai_default_limit()
        result = super().set_values()
        if tenants._nc_ai_default_limit() != before:
            tenants.sudo().search([('database_status', '=', 'ready'), ('nc_ai_own_limit', '=', False)])._nc_ai_resync()
        return result
