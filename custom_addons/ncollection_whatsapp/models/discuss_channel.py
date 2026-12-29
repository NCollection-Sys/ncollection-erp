# -*- coding: utf-8 -*-
"""A WhatsApp conversation is a Discuss channel of its own kind. The customer is never a member of it: the members are
the people of the company who read and answer, and only they can open it (Odoo's own rule for private channels)."""
from datetime import timedelta

from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models
from odoo.addons.mail.tools.discuss import Store
from odoo.exceptions import AccessError, UserError

from ..lib import text as wa_text
from .message import file_kind

OPEN_HOURS = 24


def is_whatsapp(channel):
    return channel.channel_type == 'whatsapp'


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    channel_type = fields.Selection(selection_add=[('whatsapp', 'WhatsApp Conversation')],
                                    ondelete={'whatsapp': 'cascade'})
    nc_wa_account_id = fields.Many2one('ncollection.whatsapp.account', string='WhatsApp Account', ondelete='cascade',
                                       index='btree_not_null', readonly=True)
    nc_wa_number = fields.Char(string='WhatsApp Number', index='btree_not_null', readonly=True)
    nc_wa_partner_id = fields.Many2one('res.partner', string='WhatsApp Customer', ondelete='set null',
                                       index='btree_not_null', readonly=True)
    nc_wa_last_received = fields.Datetime(string="Customer's Last Message", readonly=True)
    nc_wa_valid_until = fields.Datetime(compute='_compute_nc_wa_valid_until')

    _nc_wa_unique = models.UniqueIndex("(nc_wa_account_id, nc_wa_number) WHERE channel_type = 'whatsapp'",
                                       "There is already a conversation with this number.")
    _nc_wa_complete = models.Constraint(
        "CHECK(channel_type != 'whatsapp' OR (nc_wa_number IS NOT NULL AND nc_wa_account_id IS NOT NULL))",
        "A WhatsApp conversation has an account and a number.")

    @api.depends('nc_wa_last_received')
    def _compute_nc_wa_valid_until(self):
        for channel in self:
            last = channel.nc_wa_last_received
            channel.nc_wa_valid_until = last + timedelta(hours=OPEN_HOURS) if last else False

    def _nc_wa_open(self):
        self.ensure_one()
        return bool(self.nc_wa_valid_until and self.nc_wa_valid_until > fields.Datetime.now())

    # ------------------------------------------------------------ making one
    @api.model
    def _nc_wa_channel(self, account, number, partner, parent=None):
        """The conversation with that number; a new one starts with whoever wrote to the customer in the last 15 days,
        else with the account's default users."""
        channel = self.sudo().search([('channel_type', '=', 'whatsapp'), ('nc_wa_account_id', '=', account.id),
                                      ('nc_wa_number', '=', number)], limit=1)
        sent = parent or account._nc_last_sent(number)
        author = sent.mail_message_id.author_id if sent else self.env['res.partner']
        operators = author.user_ids.filtered(lambda u: u.active and not u.share and u.id != SUPERUSER_ID)
        if channel:
            if not channel.channel_member_ids.partner_id.user_ids.filtered(lambda u: u.active and not u.share):
                channel._add_members(users=operators or account.notify_user_ids, post_joined_message=False)
            # a conversation someone put away comes back when the customer writes
            channel.channel_member_ids.filtered('unpin_dt').unpin_dt = False
            return channel
        operators = operators or account.notify_user_ids.filtered('active')
        channel = self.sudo().with_context(install_mode=True).create({
            'channel_type': 'whatsapp', 'name': partner.name or number, 'nc_wa_account_id': account.id,
            'nc_wa_number': number, 'nc_wa_partner_id': partner.id,
            'channel_member_ids': [fields.Command.create({'partner_id': p.id}) for p in operators.partner_id],
        }).with_context(install_mode=False)
        for user in operators:
            Store(bus_channel=user).add(channel.with_user(user)).bus_send()
        ours = sent.mail_message_id if sent else self.env['mail.message']
        if ours and ours.model not in (False, 'discuss.channel') and ours.res_id and ours.model in self.env:
            record = self.env[ours.model].browse(ours.res_id).exists()
            if record:
                channel.message_post(message_type='notification', body=Markup('<div>%s <a href="#" '
                                     'data-oe-model="%s" data-oe-id="%s">%s</a></div>') % (
                    self.env._("About:"), record._name, record.id, record.display_name))
        return channel

    def _nc_wa_push(self):
        for channel in self:
            Store(bus_channel=channel).add(channel, ['nc_wa_valid_until']).bus_send()

    # ------------------------------------------------------------ what the page knows
    def _sync_field_names(self):
        names = super()._sync_field_names()
        names[None] += [Store.Attr('nc_wa_number', predicate=is_whatsapp)]
        return names

    def _to_store_defaults(self, target):
        return super()._to_store_defaults(target) + [
            Store.Attr('nc_wa_number', predicate=is_whatsapp),
            Store.Attr('nc_wa_valid_until', predicate=is_whatsapp),
            # sudo: the customer's name and picture, for the people in the conversation
            Store.One('nc_wa_partner_id', ['avatar_128', 'name'], predicate=is_whatsapp, sudo=True),
        ]

    def _types_allowing_seen_infos(self):
        return super()._types_allowing_seen_infos() + ['whatsapp']

    def _types_allowing_unfollow(self):
        return super()._types_allowing_unfollow() + ['whatsapp']

    # ------------------------------------------------------------ writing in it
    def message_post(self, *, message_type='notification', nc_wa_received=False, nc_wa_template=False, **kwargs):
        """What a member writes here goes to the customer. ``nc_wa_received`` / ``nc_wa_template`` mark a message this
        module already took care of."""
        channel = self.sudo()
        outgoing = len(channel) == 1 and channel.channel_type == 'whatsapp' and not nc_wa_received \
            and not nc_wa_template and message_type in ('comment', 'whatsapp_message')
        if not outgoing:
            return super().message_post(message_type=message_type, **kwargs)
        self._nc_wa_check_can_write(kwargs)
        if kwargs.get('subtype_xmlid') == 'mail.mt_note':
            return super().message_post(message_type='notification', **kwargs)
        message = super().message_post(message_type='whatsapp_message', **{
            **kwargs, 'subtype_xmlid': 'mail.mt_comment'})
        channel._nc_wa_send_post(message)
        return message

    def _nc_wa_check_can_write(self, values):
        if not self.env.user._is_internal():
            raise AccessError(self.env._("Only people of the team can answer on WhatsApp."))
        channel = self.sudo()
        channel.nc_wa_account_id._nc_check_licence()
        if not channel._nc_wa_open():
            raise UserError(self.env._(
                "More than 24 hours have passed since the customer's last message. Send a template instead."))
        if self.env['ncollection.whatsapp.blocklist']._nc_blocked(channel.nc_wa_account_id, [channel.nc_wa_number]):
            raise UserError(self.env._("This customer asked not to be written to."))
        for attachment in self.env['ir.attachment'].sudo().browse(values.get('attachment_ids') or []):
            if not file_kind(attachment):
                raise UserError(self.env._(
                    "WhatsApp does not take the file %(name)s. It accepts pictures (JPG, PNG up to 5 MB), videos "
                    "(MP4 up to 16 MB), sounds (MP3, M4A, OGG up to 16 MB) and documents (PDF, Word, Excel, "
                    "PowerPoint, text up to 100 MB).", name=attachment.name))
        if len(wa_text.from_html(values.get('body'))) > 4096:
            raise UserError(self.env._("A WhatsApp message has at most 4096 characters."))

    def _nc_wa_send_post(self, message):
        """The text and each file are messages of their own; the text goes under the first file that can carry it."""
        self.ensure_one()
        text = wa_text.from_html(message.body)
        Message = self.env['ncollection.whatsapp.message']
        reply = message.parent_id.sudo().nc_wa_message_ids.filtered('msg_uid')[:1] if message.parent_id else Message
        context = {'context': {'message_id': reply.msg_uid}} if reply else {}
        jobs = []
        for attachment in message.sudo().attachment_ids.sorted('id'):
            kind = file_kind(attachment)
            media = {'id': '@media'}
            if kind == 'document':
                media['filename'] = attachment.name
            if text and len(text) <= 1024 and kind in ('image', 'video', 'document'):
                media['caption'], text = text, ''
            jobs.append(({'type': kind, kind: media}, attachment))
        if text:
            jobs.insert(0, ({'type': 'text', 'text': {'preview_url': 'http' in text, 'body': text}}, None))
        queued = Message
        for index, (payload, attachment) in enumerate(jobs):
            queued |= Message._nc_queue(
                self.nc_wa_account_id, self.nc_wa_number, {**payload, **(context if not index else {})}, message,
                partner_id=self.nc_wa_partner_id.id, attachment_id=attachment and attachment.id,
                parent_id=reply.id)
        queued._nc_tell()
        queued._nc_dispatch()

    def action_nc_wa_template(self):
        """A template from the conversation: the only thing that may be sent once 24 hours have passed."""
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': self.env._("Send WhatsApp Message"), 'target': 'new',
                'res_model': 'ncollection.whatsapp.composer', 'view_mode': 'form', 'views': [(False, 'form')],
                'context': {'active_model': self._name, 'active_ids': self.ids, 'active_id': self.id}}

    def action_nc_wa_interactive(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'name': self.env._("Send an Interactive Message"), 'target': 'new',
                'res_model': 'ncollection.whatsapp.interactive.composer', 'view_mode': 'form',
                'views': [(False, 'form')], 'context': {'default_channel_id': self.id}}


class DiscussChannelMember(models.Model):
    _inherit = 'discuss.channel.member'

    def _set_last_seen_message(self, message, notify=True):
        super()._set_last_seen_message(message, notify=notify)
        channel = self.sudo().channel_id
        if channel.channel_type != 'whatsapp':
            return
        unread = self.env['ncollection.whatsapp.message'].sudo().search([
            ('account_id', '=', channel.nc_wa_account_id.id), ('number', '=', channel.nc_wa_number),
            ('message_type', '=', 'inbound'), ('mail_message_id', '<=', message.id)], limit=1)
        # marking the newest one marks all before it; done by the queue, never while a page waits
        if unread and unread.mail_message_id and not unread.read_pending and unread.state == 'received':
            unread.write({'state': 'read', 'read_pending': True})
            self.env.ref('ncollection_whatsapp.cron_send_queue').sudo()._trigger()
