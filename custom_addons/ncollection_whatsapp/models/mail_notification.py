# -*- coding: utf-8 -*-
from odoo import fields, models

from .message import FAILURES


class MailNotification(models.Model):
    _inherit = 'mail.notification'

    notification_type = fields.Selection(selection_add=[('whatsapp', 'WhatsApp')], ondelete={'whatsapp': 'cascade'})
    failure_type = fields.Selection(selection_add=[(f'nc_wa_{key}', label) for key, label in FAILURES])
    nc_wa_message_id = fields.Many2one('ncollection.whatsapp.message', string='WhatsApp Message', ondelete='cascade',
                                       index='btree_not_null')
