# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.addons.mail.tools.discuss import Store


class MailMessage(models.Model):
    _inherit = 'mail.message'

    message_type = fields.Selection(
        selection_add=[('whatsapp_message', 'WhatsApp')],
        ondelete={'whatsapp_message': lambda recs: recs.write({'message_type': 'comment'})})
    nc_wa_message_ids = fields.One2many('ncollection.whatsapp.message', 'mail_message_id', groups='base.group_system')

    def _nc_wa_status(self):
        """The least advanced of the messages it became: a text with two files is delivered when all three are."""
        self.ensure_one()
        rows = self.sudo().nc_wa_message_ids.filtered(lambda m: m.message_type == 'outbound')
        order = ('error', 'bounced', 'cancel', 'outgoing', 'sent', 'delivered', 'read', 'replied')
        return min(rows, key=lambda m: order.index(m.state) if m.state in order else 99) if rows else rows

    def _to_store_defaults(self, target):
        return super()._to_store_defaults(target) + [
            Store.Attr('nc_wa_status', predicate=lambda m: m.message_type == 'whatsapp_message',
                       value=lambda m: m._nc_wa_status().state or False),
            Store.Attr('nc_wa_reason', predicate=lambda m: m.message_type == 'whatsapp_message',
                       value=lambda m: m._nc_wa_reason()),
        ]

    def _nc_wa_reason(self):
        row = self._nc_wa_status()
        if row.state not in ('error', 'bounced', 'cancel'):
            return False
        return row.failure_reason or dict(row._fields['failure_type']._description_selection(self.env)).get(
            row.failure_type) or False

    def _nc_wa_push(self):
        for message in self:
            Store(bus_channel=message._bus_channel()).add(message, [
                Store.Attr('nc_wa_status', value=lambda m: m._nc_wa_status().state or False),
                Store.Attr('nc_wa_reason', value=lambda m: m._nc_wa_reason())]).bus_send()

    def _message_reaction(self, content, action, partner, guest, store=None):
        result = super()._message_reaction(content, action, partner, guest, store)
        self._nc_wa_react(content, action)
        return result

    @api.private
    def _nc_wa_react(self, content, action):
        """A reaction of ours in a WhatsApp conversation reaches the customer too."""
        if self.env.context.get('nc_wa_received') or self.model != 'discuss.channel' \
                or self.message_type != 'whatsapp_message':
            return
        channel = self.env['discuss.channel'].sudo().browse(self.res_id)
        source = self.sudo().nc_wa_message_ids.filtered('msg_uid')[:1]
        if channel.channel_type != 'whatsapp' or not source or not channel._nc_wa_open():
            return
        self.env['ncollection.whatsapp.message']._nc_queue(
            channel.nc_wa_account_id, channel.nc_wa_number,
            {'type': 'reaction', 'reaction': {'message_id': source.msg_uid,
                                              'emoji': content if action == 'add' else ''}},
            self.env['mail.message'], partner_id=channel.nc_wa_partner_id.id)._nc_dispatch()
