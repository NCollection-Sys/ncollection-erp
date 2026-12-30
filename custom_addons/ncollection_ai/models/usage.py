# -*- coding: utf-8 -*-
"""The monthly allowance of the AI assistant, in US dollars.

The PLATFORM decides it (ncollection_saas, on the tenant form and in the platform's Settings) and pushes it over
config-sync together with its permission to use a real provider; inside the workspace nobody can change it, an Owner
included. What was used is counted here, in this database, by ``usage_ledger`` alone. The check is made at the one
door of every call to the model (gateway_client._signed); the gateway refuses in its turn a call that may cost more
than what is left.
"""
import math

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .. import usage_ledger

EXTERNAL_PARAM = 'ncollection_ai.external_provider_authorized'
FREE_TEXT_PARAM = 'ncollection_ai.enable_free_text_questions'
POLICY_KEY = 'nc_ai_policy'
DEFAULT_LIMIT_USD = 5.0      # a workspace the platform has not told anything yet
_POLICY_FIELDS = {'ai_policy_received', 'ai_monthly_limit_usd'}


class AiUsage(models.Model):
    _name = 'ncollection.ai.usage'
    _description = 'AI assistant usage per month'
    _order = 'month desc'
    _rec_name = 'month'

    month = fields.Char(required=True, readonly=True)
    requests = fields.Integer(string='Calls to the model', readonly=True)
    input_tokens = fields.Float(string='Tokens read', digits=(16, 0), readonly=True)
    output_tokens = fields.Float(string='Tokens written', digits=(16, 0), readonly=True)
    cost_usd = fields.Float(string='Cost (USD)', digits=(16, 6), readonly=True)

    _one_per_month = models.Constraint('UNIQUE (month)', 'One line per month.')

    @api.model
    def _limit(self):
        config = self.env['ncollection.workspace.config'].sudo().get_config()
        return config.ai_monthly_limit_usd if config.ai_policy_received else DEFAULT_LIMIT_USD

    @api.model
    def _left(self):
        """Dollars left this month, or a refusal a person can read."""
        limit = self._limit()
        if limit <= 0:
            raise UserError(self.env._("The AI assistant is stopped for this company."))
        left = limit - usage_ledger.spent(self.env.registry)
        if left <= 0:
            raise UserError(self._used_up())
        return left

    @api.model
    def _used_up(self):
        return self.env._("This company has used its AI allowance for this month. The assistant answers again on "
                          "the first day of next month, or as soon as the allowance is raised.")

    @api.model
    def _summary(self):
        """This month in figures, for the readiness screen and for the platform."""
        row = self.sudo().search([('month', '=', usage_ledger.this_month())], limit=1)
        return {'month': usage_ledger.this_month(), 'cost_usd': row.cost_usd, 'requests': row.requests,
                'input_tokens': int(row.input_tokens), 'output_tokens': int(row.output_tokens)}


class WorkspaceConfig(models.Model):
    _inherit = 'ncollection.workspace.config'

    ai_policy_received = fields.Boolean(string='AI allowance set by the platform', readonly=True)
    ai_monthly_limit_usd = fields.Float(string='AI allowance per month (USD)', digits=(16, 2), readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_ai_policy_guard(*vals_list)
        return super().create(vals_list)

    def write(self, vals):
        self._nc_ai_policy_guard(vals)
        return super().write(vals)

    def _nc_ai_policy_guard(self, *vals_list):
        """Rule 4: the allowance is the platform's, also for whoever may write this record otherwise."""
        if self.env.su or not any(_POLICY_FIELDS & set(vals) for vals in vals_list):
            return
        if not self.env['res.users']._nc_actor_is_platform_admin():
            raise AccessError(self.env._("The AI allowance is set by the platform, not from inside your workspace."))

    @api.model
    def sync_from_platform(self, vals):
        policy = None
        if isinstance(vals, dict) and POLICY_KEY in vals:
            vals = dict(vals)
            policy = self._nc_ai_policy_checked(vals.pop(POLICY_KEY))
        result = super().sync_from_platform(vals)
        if policy:
            self._nc_apply_ai_policy(policy)
        # The figures go back on the same answer: the platform never reads a tenant's records.
        return dict(result, accepts_ai_policy=True, ai_usage=self.env['ncollection.ai.usage']._summary())

    @api.model
    def _nc_ai_policy_checked(self, policy):
        limit = policy.get('limit_usd') if isinstance(policy, dict) else None
        if not isinstance(policy, dict) or set(policy) != {'limit_usd', 'external'} \
                or not isinstance(policy['external'], bool) or isinstance(limit, bool) \
                or not isinstance(limit, (int, float)) or not math.isfinite(limit) or limit < 0:
            raise UserError(self.env._("The AI allowance pushed by the platform is not valid."))
        return policy

    @api.model
    def _nc_apply_ai_policy(self, policy):
        # sudo: the sync account may write this record only, not system parameters
        self.sudo().get_config().write({'ai_policy_received': True, 'ai_monthly_limit_usd': policy['limit_usd']})
        params = self.env['ir.config_parameter'].sudo()
        allowed = params.get_param(EXTERNAL_PARAM, '') == 'True'
        if policy['external'] != allowed:
            params.set_param(EXTERNAL_PARAM, str(policy['external']))
            if policy['external']:
                # A real model answers what people type, so typing is opened with it, once: a workspace
                # administrator who switches it off afterwards is not overruled by the next synchronisation.
                params.set_param(FREE_TEXT_PARAM, 'True')
