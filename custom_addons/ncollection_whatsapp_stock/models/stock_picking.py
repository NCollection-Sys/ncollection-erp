# -*- coding: utf-8 -*-
from odoo import fields, models


class StockPickingType(models.Model):
    _inherit = 'stock.picking.type'

    nc_wa_template_id = fields.Many2one(
        'ncollection.whatsapp.template', string='WhatsApp Confirmation', ondelete='set null',
        domain="[('model', '=', 'stock.picking'), ('status', '=', 'approved')]",
        help="Sent to the customer when a delivery of this type is validated.")


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _send_confirmation_email(self):
        result = super()._send_confirmation_email()
        for kind, pickings in self.filtered(lambda p: p.picking_type_id.code == 'outgoing').grouped(
                'picking_type_id').items():
            self.env['ncollection.whatsapp.composer']._nc_send_quietly(kind.sudo().nc_wa_template_id, pickings)
        return result
