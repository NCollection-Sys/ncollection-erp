# -*- coding: utf-8 -*-
"""The dialog of models/einvoicing_switch.py: one tenant, one written reason."""
from odoo import fields, models


class TenantEInvoicingWizard(models.TransientModel):
    _name = 'ncollection.tenant.einvoicing.wizard'
    _description = 'Switch On UAE E-Invoicing'

    tenant_id = fields.Many2one('ncollection.tenant', required=True, readonly=True, ondelete='cascade')
    adapter = fields.Boolean(string='A-Cube connection', default=True)
    reason = fields.Char(required=True, help="Kept with the change: who asked for it and why.")

    def action_confirm(self):
        self.ensure_one()
        self.tenant_id._nc_einvoicing_on(self.reason, adapter=self.adapter)
        return {'type': 'ir.actions.act_window_close'}
