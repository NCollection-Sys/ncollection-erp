# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError


class WhatsappInteractiveComposer(models.TransientModel):
    _name = 'ncollection.whatsapp.interactive.composer'
    _description = 'Send WhatsApp Interactive Message'

    channel_id = fields.Many2one('discuss.channel', required=True, readonly=True)
    interactive_id = fields.Many2one(
        'ncollection.whatsapp.interactive', string='Template', required=True,
        default=lambda self: self.env['ncollection.whatsapp.interactive'].search([], limit=1))
    preview_html = fields.Html(related='interactive_id.preview_html', sanitize=False)

    @api.private
    def _nc_file(self):
        attachment = self.interactive_id.sudo().header_attachment_ids[:1]
        return [(attachment.name, attachment.raw)] if attachment else []

    def action_send(self):
        self.ensure_one()
        channel, item = self.channel_id, self.interactive_id
        channel.check_access('read')
        item.check_access('read')
        if channel.channel_type != 'whatsapp':
            raise UserError(self.env._("This is not a WhatsApp conversation."))
        channel._nc_wa_check_can_write({})
        mail = channel.sudo().message_post(
            body=item._nc_chatter_body(), message_type='whatsapp_message', subtype_xmlid='mail.mt_comment',
            author_id=self.env.user.partner_id.id, attachments=self._nc_file(), nc_wa_template=True)
        owner = channel.sudo()
        message = self.env['ncollection.whatsapp.message']._nc_queue(
            owner.nc_wa_account_id, owner.nc_wa_number, item._nc_payload(), mail, interactive_id=item.id,
            partner_id=owner.nc_wa_partner_id.id, attachment_id=mail.sudo().attachment_ids[:1].id)
        message._nc_tell()
        message._nc_dispatch()
        return {'type': 'ir.actions.act_window_close'}
