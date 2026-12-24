# -*- coding: utf-8 -*-
"""The dialog of models/einvoicing_sandbox.py: which free test company this tenant becomes."""
from odoo import api, fields, models


class TenantEInvoicingSandboxWizard(models.TransientModel):
    _name = 'ncollection.tenant.einvoicing.sandbox.wizard'
    _description = 'Link a Tenant to the A-Cube Sandbox'

    @api.model
    def _default_identity(self):
        return self.env['ncollection.einvoicing.sandbox.identity'].search([('tenant_id', '=', False)], limit=1)

    tenant_id = fields.Many2one('ncollection.tenant', required=True, readonly=True, ondelete='cascade')
    identity_id = fields.Many2one(
        'ncollection.einvoicing.sandbox.identity', string='Test company', required=True, ondelete='cascade',
        domain=[('tenant_id', '=', False)], default=_default_identity)

    def action_confirm(self):
        self.ensure_one()
        self.tenant_id._nc_sandbox_link(self.identity_id)
        return {'type': 'ir.actions.act_window_close'}
