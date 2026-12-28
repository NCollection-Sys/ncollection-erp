# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.tools import html2plaintext


class MailMessage(models.Model):
    _inherit = 'mail.message'

    nc_changes = fields.Char('What happened', compute='_compute_nc_changes',
                             help="The note, or the tracked changes, in one line.")

    def _compute_nc_changes(self):
        for message in self:
            text = html2plaintext(message.body or '').strip()
            changes = [] if text else [
                '%s: %s → %s' % (change['fieldInfo']['changedField'], change['oldValue'] or '-',
                                 change['newValue'] or '-')
                for change in message.sudo().tracking_value_ids._filter_has_field_access(self.env)
                ._tracking_value_format()]
            message.nc_changes = (text or ', '.join(changes) or message.subtype_id.name or '')[:300]
