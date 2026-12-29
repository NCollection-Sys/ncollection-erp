# -*- coding: utf-8 -*-
from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def action_nc_wa_conversations(self):
        """The conversations with this contact that this person takes part in."""
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("WhatsApp Conversations"),
                'res_model': 'discuss.channel', 'view_mode': 'kanban,list',
                'domain': [('channel_type', '=', 'whatsapp'), ('nc_wa_partner_id', '=', self.id)],
                'context': {'create': False}}
