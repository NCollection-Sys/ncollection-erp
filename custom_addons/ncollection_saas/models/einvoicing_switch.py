# -*- coding: utf-8 -*-
"""The tenant form's UAE E-Invoicing switch: who may have it, is it on, and the two buttons.

No new entitlement rule: activation is the existing gated override (``_nc_enable_gated_module``), which refuses a
tenant that is not a verified UAE company and pushes the licence. Switching off archives the override: nothing is
uninstalled and no data is touched. Live reporting is not opened here: that is a server setting plus a confirmation
inside the tenant."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.ncollection_subscription.models.gated_modules import is_gated

ENGINE = 'ncollection_uae_einvoicing'
ADAPTER = 'ncollection_uae_einvoicing_acube'


class TenantEInvoicingSwitch(models.Model):
    _inherit = 'ncollection.tenant'

    nc_einvoicing_state = fields.Selection(
        [('na', 'Not for this country'), ('blocked', 'Not ready'), ('ready', 'Can be switched on'), ('on', 'On')],
        string='UAE E-Invoicing', compute='_compute_nc_einvoicing_state')
    nc_einvoicing_note = fields.Text(string='What is missing', compute='_compute_nc_einvoicing_state')

    nc_einvoicing_switched = fields.Boolean(
        string='E-invoicing decision recorded', compute='_compute_nc_einvoicing_state',
        help="An active decision exists, also when it has no effect right now.")

    def _compute_nc_einvoicing_state(self):
        for tenant in self:
            tenant.nc_einvoicing_switched = bool(tenant.module_override_ids.filtered(
                lambda o: o.active and o.mode == 'enable' and o.module_name in (ENGINE, ADAPTER)))
            tenant.nc_einvoicing_note = False
            if (tenant.country_id.code or '').upper() != 'AE':
                tenant.nc_einvoicing_state = 'na'
                continue
            eligible, reasons = tenant._nc_module_eligibility(ENGINE)
            if tenant.database_status != 'ready':
                eligible, reasons = False, [self.env._("The workspace is not ready yet.")]
            if not eligible:
                tenant.nc_einvoicing_state = 'blocked'
                tenant.nc_einvoicing_note = '\n'.join(reasons)
            else:
                tenant.nc_einvoicing_state = 'on' if ENGINE in tenant._nc_effective_module_list() else 'ready'

    def _nc_require_einvoicing_operator(self):
        """The same authority as every other per-tenant administration: on this tenant's allow-list."""
        for tenant in self:
            if not self.env.user.has_group('ncollection_subscription.group_platform_admin') \
                    or self.env.user not in tenant.sudo().platform_admin_ids:
                raise AccessError(self.env._(
                    "Only a Platform Administrator of this tenant can switch UAE e-invoicing."))

    def action_nc_einvoicing_open(self):
        self.ensure_one()
        self._nc_require_einvoicing_operator()
        return {
            'type': 'ir.actions.act_window', 'view_mode': 'form',
            'res_model': 'ncollection.tenant.einvoicing.wizard',
            'name': self.env._("Switch on UAE e-invoicing"), 'target': 'new',
            'context': {'default_tenant_id': self.id},
        }

    def _nc_einvoicing_on(self, reason, adapter=True):
        self.ensure_one()
        self._nc_require_einvoicing_operator()
        if self.database_status != 'ready':
            raise UserError(self.env._("The workspace is not ready yet."))
        # the engine first: the adapter's own gate needs it in the entitlement
        for module in (ENGINE, ADAPTER) if adapter else (ENGINE,):
            self._nc_enable_gated_module(module, reason)

    def action_nc_einvoicing_off(self):
        self.ensure_one()
        self._nc_require_einvoicing_operator()
        for module in (ADAPTER, ENGINE):
            self._nc_withdraw_gated_module(module)
        return True


class GatedOverrideAuthority(models.Model):
    """The buttons' authority, at the ORM: a gated module's row is not another platform administrator's to touch."""
    _inherit = 'ncollection.tenant.module.override'

    def _nc_check_gated_authority(self):
        if not self.env.su:
            gated = self.filtered(lambda o: is_gated((o.module_name or '').strip()))
            gated.tenant_id._nc_require_einvoicing_operator()

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._nc_check_gated_authority()
        return records

    def write(self, vals):
        self._nc_check_gated_authority()
        result = super().write(vals)
        self._nc_check_gated_authority()
        return result

    @api.ondelete(at_uninstall=False)
    def _nc_unlink_gated(self):
        self._nc_check_gated_authority()
