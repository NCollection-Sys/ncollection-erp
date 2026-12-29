# -*- coding: utf-8 -*-
"""What Meta tells us: customers' messages, what became of ours, and the state of templates.

Reached only from the webhook after its signature is verified, or from the simulation of a test account. Every item is
handled on its own, so one that cannot be read never loses the others. Meta repeats updates; a message already
recorded is left alone."""
import logging
from datetime import timedelta

from markupsafe import Markup
from psycopg2 import OperationalError

from odoo import api, fields, models

from ..lib import text as wa_text
from ..lib.graph import GraphError, kind_of
from .phone import country_code, wa_number

_logger = logging.getLogger(__name__)

RESPONSE_DAYS = 15
STOP_WORDS = {'stop', 'unsubscribe', 'توقف', 'إيقاف', 'ايقاف'}
START_WORDS = {'start', 'ابدأ', 'ابدا', 'تفعيل'}
MEDIA = ('image', 'video', 'audio', 'document', 'sticker')
EXTENSIONS = {'image/jpeg': '.jpg', 'image/png': '.png', 'image/webp': '.webp', 'video/mp4': '.mp4',
              'video/3gpp': '.3gp', 'audio/ogg': '.ogg', 'audio/mpeg': '.mp3', 'audio/mp4': '.m4a',
              'audio/aac': '.aac', 'audio/amr': '.amr', 'application/pdf': '.pdf'}


class WhatsappAccountIncoming(models.Model):
    _inherit = 'ncollection.whatsapp.account'

    @api.model
    def _nc_receive(self, data, accounts):
        """``data``: the body of one webhook call; ``accounts``: those whose secret signed it."""
        for entry in data.get('entry') or []:
            for change in entry.get('changes') or []:
                value = change.get('value') or {}
                own = accounts.filtered(lambda a, e=entry: a.account_uid == str(e.get('id')))
                phone = str((value.get('metadata') or {}).get('phone_number_id') or '')
                if phone:
                    own = own.filtered(lambda a, p=phone: a.phone_uid == p)
                if not own:
                    continue
                own.last_received = fields.Datetime.now()
                self._nc_receive_change(own, change.get('field'), value)

    @api.model
    def _nc_receive_change(self, accounts, field, value):
        if field == 'messages':
            account = accounts[0]
            for status in value.get('statuses') or []:
                self._nc_each(account._nc_receive_status, status)
            names = {c.get('wa_id'): (c.get('profile') or {}).get('name') for c in value.get('contacts') or []}
            for message in value.get('messages') or []:
                self._nc_each(account._nc_receive_message, message, names)
        elif field in ('message_template_status_update', 'message_template_quality_update',
                       'template_category_update'):
            self._nc_each(accounts._nc_receive_template, field, value)
        elif field == 'account_update' and value.get('event'):
            note = self.env._("Update from Meta: %s", str(value['event'])[:100])
            for account in accounts:
                account.message_post(body=note)

    @api.model
    def _nc_each(self, method, *args):
        try:
            with self.env.cr.savepoint():
                method(*args)
        except OperationalError:        # two updates at once: Odoo runs the whole call again
            raise
        except Exception:       # noqa: BLE001  one unreadable item must not lose the rest; its content is not logged
            _logger.exception("whatsapp: an update from Meta could not be handled")

    # ------------------------------------------------------------ what became of ours
    def _nc_receive_status(self, status):
        message = self.env['ncollection.whatsapp.message'].search(
            [('msg_uid', '=', status.get('id')), ('account_id', '=', self.id), ('message_type', '=', 'outbound')],
            limit=1)
        state = {'sent': 'sent', 'delivered': 'delivered', 'read': 'read', 'failed': 'error'}.get(status.get('status'))
        if not message or not state:
            return
        if state != 'error':
            message._nc_set_state(state)
            return
        error = (status.get('errors') or [{}])[0]
        code = error.get('code') or 0
        text = (error.get('error_data') or {}).get('details') or error.get('message') or error.get('title') or ''
        code = code if isinstance(code, int) else 0
        message._nc_failed_later(GraphError(str(text)[:400], code, kind_of(code)))

    # ------------------------------------------------------------ templates
    def _nc_receive_template(self, field, value):
        template = self.env['ncollection.whatsapp.template'].with_context(active_test=False).search(
            [('template_uid', '=', str(value.get('message_template_id') or '-')), ('account_id', 'in', self.ids)],
            limit=1)
        if not template:
            return
        if field == 'message_template_status_update':
            reason = value.get('reason')
            description = (value.get('other_info') or {}).get('description')
            template.write({
                'status': template._nc_status(value.get('event')),
                'error_message': (description or reason) if reason and reason != 'NONE' else False})
            if template.status != 'approved':
                template._nc_drop_action()
        elif field == 'message_template_quality_update':
            quality = (value.get('new_quality_score') or '').lower()
            template.quality = quality if quality in ('red', 'yellow', 'green') else 'none'
        elif (value.get('new_category') or '').lower() in ('authentication', 'marketing', 'utility'):
            template.category = value['new_category'].lower()

    # ------------------------------------------------------------ customers' messages
    def _nc_receive_message(self, data, names):
        Message = self.env['ncollection.whatsapp.message']
        uid = data.get('id')
        if not uid or Message.search_count([('msg_uid', '=', uid)], limit=1):
            return
        kind = data.get('type')
        if kind == 'system':
            self._nc_number_changed(data)
            return
        number = wa_number(self.env, '+' + str(data.get('from') or '').lstrip('+'))
        if not number:
            _logger.info("whatsapp: a message without a readable number was skipped")
            return
        parent = Message.search([('msg_uid', '=', (data.get('context') or {}).get('id') or '-'),
                                 ('account_id', '=', self.id)], limit=1)
        if kind == 'reaction':
            self._nc_receive_reaction(number, data.get('reaction') or {})
            return
        partner = self._nc_partner_of(number, names.get(str(data.get('from'))))
        body, attachments = self._nc_read(kind, data)
        channel = self.env['discuss.channel']._nc_wa_channel(self, number, partner, parent)
        mail = channel.message_post(
            body=body, attachments=attachments, author_id=partner.id, message_type='whatsapp_message',
            subtype_xmlid='mail.mt_comment', nc_wa_received=True,
            parent_id=parent.mail_message_id.id if parent.mail_message_id.model == 'discuss.channel' else False)
        Message.create({'account_id': self.id, 'number': number, 'message_type': 'inbound', 'state': 'received',
                        'msg_uid': uid, 'mail_message_id': mail.id, 'partner_id': partner.id, 'parent_id': parent.id})
        channel.sudo().nc_wa_last_received = fields.Datetime.now()
        channel._nc_wa_push()
        self._nc_answered(parent or self._nc_last_sent(number), mail, bool(parent))
        self._nc_stop_or_start(number, channel, body)

    def _nc_read(self, kind, data):
        """(html, files) of a message."""
        content = data.get(kind) if isinstance(data.get(kind), dict) else {}
        if kind == 'text':
            return wa_text.to_html(content.get('body')), []
        if kind == 'button':
            return wa_text.to_html(content.get('text')), []
        if kind == 'interactive':
            reply = content.get('list_reply') or content.get('button_reply') or {}
            text = '\n'.join(filter(None, (reply.get('title'), reply.get('description'))))
            return wa_text.to_html(text or self.env._("The customer answered a form.")), []
        if kind == 'location':
            place = ', '.join(filter(None, (content.get('name'), content.get('address'))))
            try:
                spot = f"{float(content['latitude']):.6f},{float(content['longitude']):.6f}"
            except (KeyError, TypeError, ValueError):
                return wa_text.to_html(place or self.env._("Location")), []
            return Markup('<i class="fa fa-map-marker"></i> <a target="_blank" rel="noreferrer noopener" '
                          'href="https://maps.google.com/maps?q=%s">%s</a>') % (
                              spot, place or self.env._("Location")), []
        if kind == 'contacts':
            lines = []
            for contact in data.get('contacts') or []:
                phones = ', '.join(str(p.get('phone') or '') for p in contact.get('phones') or [])
                lines.append(f"{(contact.get('name') or {}).get('formatted_name') or ''} {phones}".strip())
            return wa_text.to_html('\n'.join(lines)), []
        if kind in MEDIA:
            return self._nc_read_file(kind, content)
        return Markup('<i>%s</i>') % self.env._(
            "The customer sent something WhatsApp does not pass on to businesses."), []

    def _nc_read_file(self, kind, content):
        caption = wa_text.to_html(content.get('caption')) if content.get('caption') else Markup()
        try:
            raw, mimetype = self._nc_client().download(content.get('id'))
        except GraphError as error:
            _logger.info("whatsapp: a customer's file could not be fetched (%s)", error)
            return caption + Markup('<p><i>%s</i></p>') % self.env._(
                "The customer sent a file that could not be fetched from Meta. Ask them to send it again."), []
        name = content.get('filename') or f"{'voice' if content.get('voice') else kind}{EXTENSIONS.get(mimetype, '')}"
        info = {'voice': True} if content.get('voice') else {}
        return caption, [(name.replace('/', '-'), raw, info)] if info else [(name.replace('/', '-'), raw)]

    def _nc_receive_reaction(self, number, reaction):
        target = self.env['ncollection.whatsapp.message'].search(
            [('msg_uid', '=', reaction.get('message_id')), ('account_id', '=', self.id)], limit=1).mail_message_id
        if not target or target.model != 'discuss.channel':
            return
        partner = self._nc_partner_of(number)
        mine = self.env['mail.message.reaction'].search(
            [('message_id', '=', target.id), ('partner_id', '=', partner.id)])
        guest = self.env['mail.guest']
        for old in mine.filtered(lambda r: r.content != reaction.get('emoji')):
            target.with_context(nc_wa_received=True)._message_reaction(old.content, 'remove', partner, guest)
        if reaction.get('emoji'):
            target.with_context(nc_wa_received=True)._message_reaction(reaction['emoji'], 'add', partner, guest)

    def _nc_number_changed(self, data):
        """WhatsApp says a customer moved to another number: the conversation follows."""
        system = data.get('system') or {}
        old, new = (wa_number(self.env, '+' + str(n or '').lstrip('+'))
                    for n in (data.get('from'), system.get('wa_id')))
        if not old or not new or old == new:
            return
        channel = self.env['discuss.channel'].search([
            ('channel_type', '=', 'whatsapp'), ('nc_wa_account_id', '=', self.id),
            ('nc_wa_number', '=', old)], limit=1)
        if channel:
            channel.nc_wa_number = new
            channel.message_post(body=self.env._("The customer's number changed from %(old)s to %(new)s.",
                                                 old=old, new=new), message_type='notification')

    # ------------------------------------------------------------ who it is, who answers
    def _nc_partner_of(self, number, name=None):
        """The contact with this number (WhatsApp field first, then phone), or a new one."""
        Partner = self.env['res.partner'].sudo()
        digits = number.lstrip('+')
        companies = [('company_id', 'in', self.company_ids.ids + [False])] if self.company_ids else []
        partner = Partner.search([('nc_whatsapp', 'in', [number, digits, '00' + digits]), *companies], limit=1) \
            or Partner.search([('phone_sanitized', '=', number), *companies], limit=1)
        if partner:
            return partner
        country = self.env['res.country'].search(
            [('code', '=', country_code(number))], limit=1) if country_code(number) else False
        return Partner.create({'name': (name or '').strip()[:120] or number, 'nc_whatsapp': number, 'phone': number,
                               'country_id': country and country.id,
                               'company_id': self.company_ids.id if len(self.company_ids) == 1 and len(
                                   self.env['res.company'].sudo().search([], limit=2)) > 1 else False})

    def _nc_last_sent(self, number):
        """Our last message to that number within the response time, which decides who receives the answer."""
        return self.env['ncollection.whatsapp.message'].search([
            ('number', '=', number), ('account_id', '=', self.id), ('message_type', '=', 'outbound'),
            ('state', 'in', ('sent', 'delivered', 'read', 'replied')),
            ('create_date', '>=', fields.Datetime.now() - timedelta(days=RESPONSE_DAYS))], limit=1)

    def _nc_answered(self, sent, mail, direct):
        """Mark ours as answered, and leave the answer on the document it was about."""
        if not sent:
            return
        sent._nc_set_state('replied')
        ours = sent.mail_message_id
        if not direct or not ours or ours.model in (False, 'discuss.channel') or not ours.res_id:
            return
        record = self.env[ours.model].browse(ours.res_id).exists() if ours.model in self.env else None
        if record and hasattr(record, 'message_post'):
            record.with_context(mail_post_autofollow=False).message_post(
                body=Markup('<div><i class="fa fa-whatsapp"></i> %s</div><div dir="auto">%s</div>') % (
                    self.env._("The customer answered on WhatsApp:"), mail.body or ''),
                author_id=mail.author_id.id, message_type='notification', subtype_xmlid='mail.mt_note')

    def _nc_stop_or_start(self, number, channel, body):
        word = body.striptags().strip().strip('.!').lower() if body else ''
        if word not in STOP_WORDS | START_WORDS:
            return
        blocked = self.env['ncollection.whatsapp.blocklist']._nc_blocked(self, [number])
        if (word in STOP_WORDS) == bool(blocked):
            return
        self.env['ncollection.whatsapp.blocklist']._nc_set(self, number, word in STOP_WORDS)
        channel.message_post(message_type='notification', body=self.env._(
            "The customer asked to stop. Nothing more is sent to this number until they write 'start'.")
            if word in STOP_WORDS else self.env._("The customer may be written to again."))
