# -*- coding: utf-8 -*-
import base64

from odoo import api, fields, models
from odoo.exceptions import UserError

MAX_IMAGE = 5 * 1024 * 1024


class PosConfig(models.Model):
    _inherit = 'pos.config'

    nc_wa_template_id = fields.Many2one(
        'ncollection.whatsapp.template', string='WhatsApp Receipt', ondelete='set null',
        domain="[('model', '=', 'pos.order'), ('status', '=', 'approved')]",
        help="Shows a WhatsApp button on the receipt page. A template with a picture in its header carries the "
             "receipt.")
    nc_wa_offered = fields.Boolean(compute='_compute_nc_wa_offered')

    @api.depends('nc_wa_template_id')
    def _compute_nc_wa_offered(self):
        licensed = self.env['ncollection.whatsapp.account']._nc_licensed()
        for config in self:
            config.nc_wa_offered = licensed and config.sudo().nc_wa_template_id.status == 'approved'


class PosOrder(models.Model):
    _inherit = 'pos.order'

    def action_nc_send_receipt_on_whatsapp(self, phone, ticket_image=False, _basic_image=False):
        self.ensure_one()
        self.check_access('read')
        template = self.config_id.sudo().nc_wa_template_id
        if not template or not phone:
            return
        target = self.env['ncollection.whatsapp.composer']._nc_target(template, self, phone)
        if not target[1][0]:
            raise UserError(self.env._(
                "Invalid number: make sure to set a country on the Contact or to specify the country code."))
        attachment = self.env['ir.attachment']
        if template.header_type == 'image' and ticket_image and len(ticket_image) < MAX_IMAGE:
            attachment = attachment.create({
                'name': f'{self.name}.jpg'.replace('/', '-'), 'raw': base64.b64decode(ticket_image),
                'mimetype': 'image/jpeg', 'res_model': 'pos.order', 'res_id': self.id})
        # sudo on the template: a cashier has no WhatsApp rights, the shop's settings chose it
        self.env['ncollection.whatsapp.composer']._nc_send(template, [target], attachment=attachment)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    nc_wa_pos_template_id = fields.Many2one(related='pos_config_id.nc_wa_template_id', readonly=False)
