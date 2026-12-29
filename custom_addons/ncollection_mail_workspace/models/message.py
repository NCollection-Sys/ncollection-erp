"""One e-mail in a mailbox folder: received (synchronised from IMAP) or
written here (draft, scheduled, sent). The individual composer edits the body
with Email Marketing's own editor and template gallery (``mass_mailing_html``):
a one-to-one message, never a mailing."""
import logging
import re
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL, email_normalize, email_split, html_sanitize
from odoo.tools.mail import html_to_inner_content
from odoo.tools.mail import formataddr

from odoo.addons.ncollection_mass_mailing.models.sent_emails import block_remote_images

from .mailbox import FOLDER_KINDS

_logger = logging.getLogger(__name__)

MAX_RECIPIENTS = 50
SEND_LIMIT_PARAM = 'ncollection_mail_workspace.hourly_send_limit'
SERVER_FIELDS = ('uid', 'in_reply_to', 'references', 'thread_key', 'message_id', 'folder_id', 'email_from',
                 'replied', 'mail_mail_id', 'failure_reason', 'pending_imap', 'date', 'quote_html')
# a quoted reply never re-loads the sender's remote images (tracking beacons)
REMOTE_IMG = re.compile(r'<img\b[^>]*\bsrc=["\']?(?:https?:)?//[^>]*>', re.I)


class NcMailFolder(models.Model):
    _name = 'nc.mail.folder'
    _description = 'Mail folder'
    _order = 'mailbox_id, sequence, name'

    name = fields.Char(required=True)
    mailbox_id = fields.Many2one('nc.mail.mailbox', required=True, ondelete='cascade', index=True)
    kind = fields.Selection(FOLDER_KINDS, required=True, default='custom')
    sequence = fields.Integer(default=20)
    imap_name = fields.Char(readonly=True)
    uidvalidity = fields.Char(readonly=True)
    last_uid = fields.Integer(readonly=True)
    unread_count = fields.Integer(compute='_compute_counts')
    total_count = fields.Integer(compute='_compute_counts')

    def _compute_counts(self):
        Message = self.env['nc.mail.message']
        unread = dict(Message._read_group([('folder_id', 'in', self.ids), ('is_read', '=', False)],
                                          ['folder_id'], ['__count']))
        total = dict(Message._read_group([('folder_id', 'in', self.ids)], ['folder_id'], ['__count']))
        for folder in self:
            folder.unread_count = unread.get(folder, 0)
            folder.total_count = total.get(folder, 0)


class NcMailSendLog(models.Model):
    """Append-only audit of what was sent, by whom, as which mailbox."""
    _name = 'nc.mail.send.log'
    _description = 'Mail workspace send log'
    _order = 'id desc'

    user_id = fields.Many2one('res.users', readonly=True)
    mailbox_id = fields.Many2one('nc.mail.mailbox', readonly=True, ondelete='set null')
    message_id = fields.Many2one('nc.mail.message', readonly=True, ondelete='set null')
    recipients = fields.Integer(readonly=True)
    action = fields.Selection([('send', 'Sent'), ('schedule', 'Scheduled'), ('fail', 'Failed')], readonly=True)
    detail = fields.Char(readonly=True)

    def write(self, vals):
        if not self.env.su:
            raise AccessError(self.env._('The send log cannot be changed.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            raise AccessError(self.env._('The send log cannot be deleted.'))  # pylint: disable=no-raise-unlink
        return super().unlink()


class NcMailMessage(models.Model):
    _name = 'nc.mail.message'
    _description = 'Mailbox e-mail'
    _order = 'date desc, id desc'
    _rec_name = 'subject'

    mailbox_id = fields.Many2one('nc.mail.mailbox', required=True, index=True, ondelete='cascade',
                                 domain=lambda s: [('user_ids', 'in', s.env.uid)])
    company_id = fields.Many2one(related='mailbox_id.company_id', store=True)
    folder_id = fields.Many2one('nc.mail.folder', index=True, ondelete='set null')
    folder_kind = fields.Selection(related='folder_id.kind', store=True)
    direction = fields.Selection([('in', 'Received'), ('out', 'Written here')], default='out', required=True,
                                 readonly=True)
    state = fields.Selection([
        ('received', 'Received'), ('draft', 'Draft'), ('scheduled', 'Scheduled'),
        ('sent', 'Sent'), ('failed', 'Failed')], default='draft', required=True, readonly=True)
    uid = fields.Integer('IMAP UID', readonly=True)
    message_id = fields.Char('Message-ID', index=True, readonly=True, copy=False)
    in_reply_to = fields.Char(readonly=True, copy=False)
    references = fields.Text(readonly=True, copy=False)
    thread_key = fields.Char(index=True, readonly=True, copy=False)
    parent_id = fields.Many2one('nc.mail.message', 'Replying to', readonly=True, ondelete='set null')
    subject = fields.Char()
    email_from = fields.Char('From', readonly=True)
    email_to = fields.Char('To')
    email_cc = fields.Char('Cc')
    email_bcc = fields.Char('Bcc')
    date = fields.Datetime(default=fields.Datetime.now, readonly=True, index=True)
    scheduled_at = fields.Datetime('Send at')
    # composer: the same pair of fields and editor as a mailing (template gallery + builder)
    body_arch = fields.Html('Body', sanitize=False)
    body_html = fields.Html(sanitize='email_outgoing')
    # REQ-002: a reply / forward is an ordinary e-mail. The new text is body_html (a plain rich-text editor, focus at
    # the top); the earlier message is kept APART in quote_html (server-derived from quote_source_id, never from the
    # client), shown folded under the editor and appended below the new text only when the e-mail leaves.
    nc_compose_mode = fields.Selection([('new', 'New'), ('reply', 'Reply'), ('forward', 'Forward')],
                                       default='new', readonly=True, copy=False)
    quote_source_id = fields.Many2one('nc.mail.message', 'Quoted e-mail', readonly=True, ondelete='set null',
                                      copy=False)
    quote_html = fields.Html('Quoted history', sanitize='email_outgoing', readonly=True, copy=False)
    nc_show_quote = fields.Boolean('Show quoted history')
    nc_reply_warning = fields.Char(readonly=True, copy=False)
    mailing_model_id = fields.Many2one('ir.model', default=lambda s: s.env['ir.model']._get('res.partner'),
                                       ondelete='cascade')
    preview = fields.Char(compute='_compute_preview', store=True)
    is_read = fields.Boolean(default=True)
    starred = fields.Boolean()
    important = fields.Boolean()
    attachment_ids = fields.Many2many('ir.attachment', string='Attachments')
    has_attachments = fields.Boolean(compute='_compute_has_attachments', store=True)
    partner_id = fields.Many2one('res.partner', string='Contact', index='btree_not_null')
    is_reply = fields.Boolean(compute='_compute_is_reply', store=True)
    # Email Marketing R04-C: what a RECEIVED row really is, decided from its headers when it is synced (Auto-Submitted,
    # multipart/report, the sender against the workspace's own mailboxes, the folder) - never from the subject alone.
    nc_kind = fields.Selection([
        ('new', 'New email'), ('reply', 'Reply'), ('outgoing', 'Sent by this workspace'),
        ('bounce', 'Delivery notification'), ('auto', 'Automatic reply')], string='Kind', index=True, readonly=True)
    replied = fields.Boolean(readonly=True)
    mail_mail_id = fields.Many2one('mail.mail', readonly=True, ondelete='set null', index='btree_not_null')
    failure_reason = fields.Char(readonly=True)
    pending_imap = fields.Char(readonly=True, help='A change not yet applied on the server (retried at sync).')

    @api.depends('body_html')
    def _compute_preview(self):
        for msg in self:
            msg.preview = ' '.join(html_to_inner_content(msg.body_html or '').split())[:200]

    @api.depends('attachment_ids')
    def _compute_has_attachments(self):
        for msg in self:
            msg.has_attachments = bool(msg.attachment_ids)

    @api.depends('in_reply_to', 'parent_id', 'nc_kind')
    def _compute_is_reply(self):
        for msg in self:
            if msg.direction == 'in' and msg.nc_kind:
                # a bounce or an auto-reply quotes the original's Message-ID too; only a correspondent's answer is one
                msg.is_reply = msg.nc_kind == 'reply'
            else:
                msg.is_reply = bool(msg.in_reply_to or msg.parent_id)

    # --- validation -----------------------------------------------------
    @api.constrains('subject', 'email_to', 'email_cc', 'email_bcc')
    def _check_headers(self):
        for msg in self:
            for value in (msg.subject, msg.email_to, msg.email_cc, msg.email_bcc):
                if value and ('\r' in value or '\n' in value):
                    raise ValidationError(self.env._('Line breaks are not allowed in e-mail headers.'))
            if msg.direction == 'out':
                for value in (msg.email_to, msg.email_cc, msg.email_bcc):
                    for chunk in filter(None, (c.strip() for c in (value or '').split(','))):
                        if not email_split(chunk):
                            raise ValidationError(self.env._('"%s" is not a valid e-mail address.', chunk))

    def _nc_recipients(self):
        self.ensure_one()
        addrs = []
        for value in (self.email_to, self.email_cc, self.email_bcc):
            addrs += email_split(value or '')
        return addrs

    @api.model
    def default_get(self, fields_list):
        """An unsaved reply already shows its quoted history (folded) and its warning. Display only: create() builds
        both again from the source and never takes them from the client."""
        values = super().default_get(fields_list)
        for name in ('quote_html', 'nc_reply_warning'):
            values.pop(name, None)   # never from a client's default_* context
        source_id = values.get('quote_source_id') or self.env.context.get('default_quote_source_id')
        if source_id and {'quote_html', 'nc_reply_warning'} & set(fields_list):
            source = self.browse(int(source_id)).exists()
            if source:
                source.check_access('read')
                source.mailbox_id._nc_check_member()
                values.update({name: value for name, value in (
                    ('quote_html', source._nc_quote()), ('nc_reply_warning', source._nc_reply_warning()))
                    if name in fields_list})
        return values

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            # server-derived fields are never taken from the client, as values or as context defaults
            ctx = {k: v for k, v in self.env.context.items() if k not in {
                'default_%s' % f for f in SERVER_FIELDS + (
                    'parent_id', 'mailbox_id', 'direction', 'state', 'quote_source_id', 'nc_reply_warning')}}
            for vals in vals_list:
                for key in ('parent_id', 'mailbox_id', 'quote_source_id'):
                    if key not in vals and self.env.context.get('default_' + key):
                        vals[key] = self.env.context['default_' + key]
            self = self.with_context(**ctx)  # noqa: PLW0642
        for vals in vals_list:
            if not self.env.su:
                vals['direction'] = 'out'
                vals['state'] = 'draft'
                for key in SERVER_FIELDS:
                    vals.pop(key, None)
                if vals.get('parent_id'):
                    # reply headers come from the parent the user may read, never from the client
                    parent = self.browse(int(vals['parent_id'])).exists()
                    parent.check_access('read')
                    parent.mailbox_id._nc_check_member()
                    vals.update({'in_reply_to': parent.message_id, 'thread_key': parent.thread_key,
                                 'references': ' '.join(filter(None, [parent.references, parent.message_id]))})
                vals.pop('nc_reply_warning', None)
                if vals.get('quote_source_id'):
                    # REQ-002: the quoted history is rebuilt here from an e-mail the user may read, never sent by
                    # the client (quote_html is a server field)
                    source = self.browse(int(vals['quote_source_id'])).exists()
                    source.check_access('read')
                    source.mailbox_id._nc_check_member()
                    vals['quote_html'] = source._nc_quote()
                    vals['nc_reply_warning'] = source._nc_reply_warning()
                self.env['nc.mail.mailbox'].browse(vals.get('mailbox_id'))._nc_check_member()
        msgs = super().create(vals_list)
        for msg in msgs.filtered(lambda m: m.direction == 'out' and not m.folder_id):
            vals = {'folder_id': msg.mailbox_id._nc_folder('drafts').id}
            if not msg.body_arch and not msg.body_html and msg.mailbox_id.signature:
                vals['body_arch'] = vals['body_html'] = Markup('<p><br/></p>') + msg.mailbox_id.signature
            msg.sudo().write(vals)
        return msgs

    def write(self, vals):
        if not self.env.su:
            editable = {'email_to', 'email_cc', 'email_bcc', 'subject', 'body_arch', 'body_html',
                        'attachment_ids', 'scheduled_at', 'mailbox_id', 'partner_id', 'mailing_model_id',
                        'nc_show_quote'}
            if set(vals) - editable:
                raise AccessError(self.env._('Use the mailbox actions to change this e-mail.'))
            for msg in self:
                if msg.direction == 'in' or msg.state not in ('draft', 'failed'):
                    raise UserError(self.env._('Only a draft can be edited.'))
                msg.mailbox_id._nc_check_member()
            if vals.get('mailbox_id'):
                self.env['nc.mail.mailbox'].browse(vals['mailbox_id'])._nc_check_member()
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(m.direction == 'in' or m.state in ('sent', 'scheduled') for m in self):
            # pylint: disable-next=no-raise-unlink
            raise UserError(self.env._('Received and sent e-mails are moved to Trash, not deleted.'))
        return super().unlink()

    # --- sending --------------------------------------------------------
    def _nc_check_rate(self, count):
        limit = int(self.env['ir.config_parameter'].sudo().get_param(SEND_LIMIT_PARAM, 200))
        since = fields.Datetime.now() - timedelta(hours=1)
        logs = self.env['nc.mail.send.log'].sudo().search([
            ('user_id', '=', self.env.uid), ('action', 'in', ('send', 'schedule')), ('create_date', '>=', since)])
        if sum(logs.mapped('recipients')) + count > limit:
            raise UserError(self.env._('Hourly sending limit reached (%s recipients). Try again later.', limit))

    def _nc_validate_send(self):
        self.ensure_one()
        if self.direction != 'out' or self.state not in ('draft', 'failed', 'scheduled'):
            raise UserError(self.env._('This e-mail cannot be sent.'))
        self.mailbox_id._nc_check_member()
        if not self.mailbox_id.mail_server_id:
            raise UserError(self.env._('Mailbox %s has no outgoing mail server. Ask a Mailbox Manager to connect one.',
                                       self.mailbox_id.email))
        recipients = self._nc_recipients()
        if not recipients:
            raise UserError(self.env._('Add at least one recipient.'))
        if len(recipients) > MAX_RECIPIENTS:
            raise UserError(self.env._('An individual e-mail has at most %s recipients. Use a mailing for more.',
                                       MAX_RECIPIENTS))
        return recipients

    def _nc_back(self):
        return {'type': 'ir.actions.client', 'tag': 'nc_mail_workspace', 'target': 'main'}

    def action_send(self):
        for msg in self:
            recipients = msg._nc_validate_send()
            msg._nc_check_rate(len(recipients))
            msg.sudo()._nc_deliver(self.env.user)
        return self._nc_back()

    def action_schedule(self):
        for msg in self:
            recipients = msg._nc_validate_send()
            if not msg.scheduled_at or msg.scheduled_at <= fields.Datetime.now():
                raise UserError(self.env._('Choose a date and time in the future.'))
            msg._nc_check_rate(len(recipients))
            msg.sudo().write({'state': 'scheduled', 'folder_id': msg.mailbox_id._nc_folder('scheduled').id})
            self.env['nc.mail.send.log'].sudo().create({
                'user_id': self.env.uid, 'mailbox_id': msg.mailbox_id.id, 'message_id': msg.id,
                'recipients': len(recipients), 'action': 'schedule'})
        return self._nc_back()

    def action_cancel_schedule(self):
        for msg in self.filtered(lambda m: m.state == 'scheduled'):
            msg.mailbox_id._nc_check_member()
            if msg.create_uid != self.env.user:
                raise UserError(self.env._('Only the author can cancel a scheduled e-mail.'))
            msg.sudo().write({'state': 'draft', 'folder_id': msg.mailbox_id._nc_folder('drafts').id})
        return True

    def action_save_draft(self):
        return self._nc_back()

    def nc_action_discard(self):
        """REQ-002: Discard a reply / forward draft (only a draft written here is ever deleted)."""
        for msg in self:
            msg.mailbox_id._nc_check_member()
            if msg.direction != 'out' or msg.state not in ('draft', 'failed'):
                raise UserError(self.env._('Only a draft can be discarded.'))
        self.unlink()
        return self._nc_back()

    def _nc_lock_for_send(self):
        """Take the rows the send updates AT THE END (this e-mail, the one it answers) BEFORE anything leaves.

        An SMTP delivery cannot be rolled back, and a request that loses a write conflict is run again by the server:
        two people answering the same e-mail in the same second (or a double Send) delivered the second answer twice.
        With the rows taken first the conflict happens here, the request starts again with nothing sent, and a message
        sent meanwhile is refused by _nc_validate_send."""
        self.env.flush_all()
        self.env.cr.execute(SQL("SELECT id FROM %s WHERE id IN %s ORDER BY id FOR NO KEY UPDATE",
                                SQL.identifier(self._table), tuple((self | self.parent_id).ids)))

    def _nc_deliver(self, author):
        """Runs as superuser AFTER the membership / limit checks of the author."""
        self.ensure_one()
        self._nc_lock_for_send()
        box = self.mailbox_id
        # only sanitised HTML ever leaves: body_html is sanitize='email_outgoing'; the editor's raw body_arch is
        # sanitised the same way before it can be a fallback
        body = self.body_html or html_sanitize(self.body_arch or '', sanitize_style=True, strip_classes=False) or ''
        if self.quote_html:
            # REQ-002: the new text first, the quoted history under it (both sanitised fields)
            body = Markup(body) + Markup('<div class="gmail_quote nc_quote">') + self.quote_html + Markup('</div>')
        headers = {}
        if self.in_reply_to:
            headers['In-Reply-To'] = self.in_reply_to
            headers['References'] = ' '.join(filter(None, [self.references or '', self.in_reply_to]))
        sender = formataddr((author.name or '', box.email))
        base = {
            'subject': self.subject or '',
            'body_html': body,
            'email_from': sender,
            'reply_to': box.email,
            'mail_server_id': box.mail_server_id.id,
            'attachment_ids': [(6, 0, self.attachment_ids.ids)],
            'headers': repr(headers) if headers else False,
            'auto_delete': False,
        }
        mail = self.env['mail.mail'].create(dict(base, email_to=self.email_to or '', email_cc=self.email_cc or ''))
        bcc_mails = self.env['mail.mail']
        for bcc in email_split(self.email_bcc or ''):
            # Bcc: a separate copy per hidden recipient, never a visible header
            bcc_mails |= self.env['mail.mail'].create(dict(base, email_to=bcc))
        # the composer records its own row below: the generic Sent index (outgoing.py) must not add a second one
        (mail | bcc_mails).with_context(nc_workspace_send=True).send(raise_exception=False)
        if mail.state == 'exception':
            self.write({'state': 'failed', 'failure_reason': (mail.failure_reason or '')[:250],
                        'mail_mail_id': mail.id})
            action = 'fail'
        else:
            self.write({'state': 'sent', 'date': fields.Datetime.now(), 'failure_reason': False,
                        'folder_id': box._nc_folder('sent').id, 'mail_mail_id': mail.id,
                        'message_id': mail.message_id, 'email_from': sender,
                        'thread_key': self.thread_key or mail.message_id})
            if self.parent_id:
                self.parent_id.replied = True
            action = 'send'
            self._nc_log_on_contacts()
        self.env['nc.mail.send.log'].create({
            'user_id': author.id, 'mailbox_id': box.id, 'message_id': self.id,
            'recipients': len(self._nc_recipients()), 'action': action,
            'detail': self.failure_reason or False})

    @api.model
    def _cron_send_scheduled(self):
        due = self.sudo().search([('state', '=', 'scheduled'), ('scheduled_at', '<=', fields.Datetime.now())],
                                 limit=50)
        for msg in due:
            author = msg.create_uid
            try:
                if author not in msg.mailbox_id.user_ids or not author.active:
                    raise AccessError(self.env._('The author is no longer a member of this mailbox.'))
                msg._nc_deliver(author)
            except Exception as exc:  # noqa: BLE001
                msg.write({'state': 'failed', 'failure_reason': str(exc)[:250]})
            self.env['ir.cron']._commit_progress(1)

    # --- reply / forward / compose --------------------------------------
    def _nc_composer_view(self, mode):
        """A new e-mail keeps the campaign editor and template gallery; a reply / forward (REQ-002) is an ordinary
        e-mail: a plain rich-text editor with the quoted history folded under it, never the campaign builder."""
        xmlid = 'view_nc_mail_message_composer' if mode in (False, 'new') else 'view_nc_mail_message_reply_composer'
        return self.env.ref('ncollection_mail_workspace.' + xmlid).id

    def _nc_composer_action(self, vals):
        """An UNSAVED composer (defaults only). Nothing exists until saved."""
        mode = vals.get('nc_compose_mode', 'new')
        box = self.env['nc.mail.mailbox'].browse(vals.get('mailbox_id')).sudo()
        if mode != 'new' and box.signature:
            # shown under the writing area, so what the user sees is what is sent; create() never adds it afterwards
            vals = dict(vals, body_html=Markup('<p><br/></p>') + box.signature)
        context = {'default_%s' % key: value for key, value in vals.items()}
        names = {'new': self.env._('New Message'), 'reply': self.env._('Reply'), 'forward': self.env._('Forward')}
        return {
            'type': 'ir.actions.act_window', 'res_model': 'nc.mail.message',
            'views': [(self._nc_composer_view(mode), 'form')],
            'target': 'current', 'name': names[mode], 'context': context,
        }

    def nc_open_composer(self):
        """Re-open a saved draft in the composer it was written in."""
        self.ensure_one()
        self.check_access('read')
        return {
            'type': 'ir.actions.act_window', 'res_model': 'nc.mail.message', 'res_id': self.id,
            'views': [(self._nc_composer_view(self.nc_compose_mode), 'form')], 'target': 'current',
        }

    @api.model
    def nc_compose(self, to='', partner_id=False, mailbox_id=False):
        boxes = self.env['nc.mail.mailbox']._nc_my_mailboxes()
        if not boxes:
            raise UserError(self.env._('You are not a member of any mailbox yet. Ask a Mailbox Manager to add you.'))
        box = boxes.filtered(lambda b: b.id == mailbox_id)[:1] or boxes.filtered('is_default')[:1] or boxes[:1]
        partner = self.env['res.partner'].browse(int(partner_id)).exists() if partner_id else self.env['res.partner']
        if partner:
            partner.check_access('read')
            to = to or partner.email or ''
        return self._nc_composer_action({'mailbox_id': box.id, 'email_to': to or '', 'partner_id': partner.id})

    def _nc_quote(self):
        """The earlier e-mail as quoted history: its sanitised body, remote images removed (no tracking beacon is
        re-loaded by a reply)."""
        self.ensure_one()
        return Markup('<blockquote style="border-left:2px solid #ccc;padding-left:8px;margin-left:0">'
                      '<p>%s</p>%s</blockquote>') % (
            self.env._('On %(date)s, %(sender)s wrote:', date=fields.Datetime.to_string(self.date),
                       sender=self.email_from or ''),
            Markup(REMOTE_IMG.sub('', str(self.body_html or ''))))

    def _nc_reply_warning(self):
        self.ensure_one()
        if self.nc_kind == 'bounce':
            return self.env._('You are replying to an automatic delivery notification: the mail server that sent it '
                              'does not read replies. Write to the original recipient instead.')
        if self.nc_kind == 'auto':
            return self.env._('You are replying to an automatic reply (out of office, ticket robot ...): it may not '
                              'be read by a person.')
        return False

    def _nc_own_addresses(self):
        """The addresses that are THIS user's side of the conversation: the mailbox the e-mail is in, and the other
        mailboxes the user is a member of. A colleague's mailbox is a real correspondent, never dropped (REQ-002)."""
        boxes = self.mailbox_id | self.env['nc.mail.mailbox']._nc_my_mailboxes()
        return {email_normalize(e) for e in boxes.sudo().mapped('email') if email_normalize(e)}

    def _nc_reply_recipients(self, reply_all=False):
        """(to, cc) of a reply. To = the sender; for an e-mail this mailbox wrote itself (a sent copy), the people it
        was written to. Only this mailbox's own address is never a To. Reply All adds every other genuine To / Cc
        address once, without the user's own mailboxes and without duplicates."""
        self.ensure_one()
        own = self._nc_own_addresses()
        me = email_normalize(self.mailbox_id.sudo().email or '')
        sender = email_split(self.email_from or '')
        if self.direction == 'out' or (sender and me and email_normalize(sender[0]) == me):
            # our own e-mail (a sent copy): reply to whom it was written to
            to_list = email_split(self.email_to or '')
        else:
            to_list = sender
        to_list = [a for a in to_list if email_normalize(a) and email_normalize(a) != me]
        seen = {email_normalize(a) for a in to_list}
        to_list = list(dict.fromkeys(to_list))
        cc_list = []
        if reply_all:
            for addr in email_split(','.join(filter(None, [self.email_to, self.email_cc]))):
                norm = email_normalize(addr)
                if norm and norm not in own and norm not in seen:
                    seen.add(norm)
                    cc_list.append(addr)
        return ', '.join(to_list), ', '.join(cc_list)

    def action_reply(self, reply_all=False):
        self.ensure_one()
        self.check_access('read')
        self.mailbox_id._nc_check_member()
        to, cc = self._nc_reply_recipients(reply_all)
        subject = self.subject or ''
        if not subject.lower().startswith('re:'):
            subject = 'Re: ' + subject
        return self._nc_composer_action({
            'mailbox_id': self.mailbox_id.id, 'email_to': to, 'email_cc': cc, 'subject': subject,
            'partner_id': self.partner_id.id, 'parent_id': self.id, 'nc_compose_mode': 'reply',
            'quote_source_id': self.id,
        })

    def action_reply_all(self):
        return self.action_reply(reply_all=True)

    def action_forward(self):
        self.ensure_one()
        self.check_access('read')
        self.mailbox_id._nc_check_member()
        subject = self.subject or ''
        if not subject.lower().startswith('fwd:'):
            subject = 'Fwd: ' + subject
        copies = self.env['ir.attachment']
        for att in self.attachment_ids.sudo():
            copies |= att.copy({'res_model': 'nc.mail.message', 'res_id': 0})
        return self._nc_composer_action({
            'mailbox_id': self.mailbox_id.id, 'subject': subject, 'nc_compose_mode': 'forward',
            'quote_source_id': self.id, 'nc_show_quote': True, 'attachment_ids': [(6, 0, copies.ids)]})

    # --- user actions on mail -------------------------------------------
    def _nc_member_check_all(self):
        self.check_access('read')
        for box in self.mailbox_id:
            box._nc_check_member()

    def nc_set_read(self, value=True):
        self._nc_member_check_all()
        self.sudo().write({'is_read': bool(value)})
        self.filtered('uid').sudo()._nc_push_flags('\\Seen', bool(value))
        return True

    def nc_set_star(self, value=True):
        self._nc_member_check_all()
        self.sudo().write({'starred': bool(value)})
        self.filtered('uid').sudo()._nc_push_flags('\\Flagged', bool(value))
        return True

    def nc_set_important(self, value=True):
        self._nc_member_check_all()
        self.sudo().write({'important': bool(value)})
        return True

    def nc_move(self, folder_id):
        self._nc_member_check_all()
        folder = self.env['nc.mail.folder'].browse(int(folder_id)).exists()
        if not folder:
            raise UserError(self.env._('Folder not found.'))
        folder.check_access('read')
        if any(m.mailbox_id != folder.mailbox_id for m in self):
            raise UserError(self.env._('An e-mail can only be moved within its own mailbox.'))
        self.sudo()._nc_push_move(folder)
        return True

    def nc_trash(self):
        self._nc_member_check_all()
        for box in self.mailbox_id:
            mine = self.filtered(lambda m: m.mailbox_id == box)
            drafts = mine.filtered(lambda m: m.direction == 'out' and m.state in ('draft', 'failed'))
            drafts.unlink()
            (mine - drafts).sudo()._nc_push_move(box._nc_folder('trash'))
        return True

    def nc_spam(self):
        self._nc_member_check_all()
        for box in self.mailbox_id:
            self.filtered(lambda m: m.mailbox_id == box).sudo()._nc_push_move(box._nc_folder('spam'))
        return True

    def nc_read_message(self):
        """Reading-pane payload. Body sanitised at sync; remote images blocked until asked."""
        self.ensure_one()
        self._nc_member_check_all()
        if not self.is_read:
            self.nc_set_read(True)
        thread = self.search([('thread_key', '=', self.thread_key), ('mailbox_id', '=', self.mailbox_id.id)],
                             order='date asc, id asc') if self.thread_key else self
        return {'thread': [{
            'id': m.id, 'subject': m.subject or '', 'from': m.email_from or '', 'to': m.email_to or '',
            'cc': m.email_cc or '', 'date': fields.Datetime.to_string(m.date), 'state': m.state,
            'direction': m.direction, 'body': block_remote_images(str(m._nc_sent_body())),
            'recipients': m._nc_sent_recipients() if m._nc_is_sent() else [],
            'attachments': [{'id': a.id, 'name': a.name, 'size': a.file_size, 'mimetype': a.mimetype}
                            for a in m.attachment_ids],
            'partner': m.partner_id and {'id': m.partner_id.id, 'name': m.partner_id.display_name} or False,
        } for m in thread]}

    # --- workspace listing ----------------------------------------------
    @api.model
    def nc_workspace_state(self):
        boxes = self.env['nc.mail.mailbox']._nc_my_mailboxes()
        return {
            'mailboxes': [{
                'id': b.id, 'name': b.name, 'email': b.email,
                'state': ('not_connected' if not b._nc_is_connected()
                          else 'pending' if b.sync_state == 'not_connected' else b.sync_state),
                'last_sync': fields.Datetime.to_string(b.last_sync) if b.last_sync else False,
                'last_attempt': fields.Datetime.to_string(b.last_attempt) if b.last_attempt else False,
                'unread': b.unread_count,
                'error': b.last_error or False, 'can_send': bool(b.mail_server_id),
                'folders': [{'id': f.id, 'name': f.name, 'kind': f.kind, 'unread': f.unread_count,
                             'total': f.total_count} for f in b.folder_ids],
            } for b in boxes],
            'is_manager': self.env.user.has_group('ncollection_mail_workspace.group_mail_workspace_manager'),
            # N02: a manager sees the mailboxes of his companies he has not joined (names only), with "Join"
            'unjoined': [{'id': b.id, 'name': b.name, 'email': b.email} for b in self.env['nc.mail.mailbox'].search(
                [('user_ids', 'not in', self.env.uid)])] if self.env.user.has_group(
                    'ncollection_mail_workspace.group_mail_workspace_manager') else [],
        }

    @api.model
    def nc_list(self, mailbox_id=False, kind='inbox', folder_id=False, search='', flt='', offset=0, limit=50):
        domain = [('mailbox_id.user_ids', 'in', self.env.uid), ('nc_duplicate', '=', False),
                  # recorded as sent before 19.0.1.6.0 although it had no recipient, so it never left (outgoing.py)
                  '|', '|', '|', '|', ('direction', '=', 'in'), ('state', '!=', 'sent'), ('email_to', '!=', False),
                  ('email_cc', '!=', False), ('email_bcc', '!=', False)]
        if mailbox_id:
            domain.append(('mailbox_id', '=', int(mailbox_id)))
        if folder_id:
            domain.append(('folder_id', '=', int(folder_id)))
        elif kind:
            domain.append(('folder_kind', '=', kind))
        if search:
            domain += ['|', '|', '|', ('subject', 'ilike', search), ('email_from', 'ilike', search),
                       ('email_to', 'ilike', search), ('preview', 'ilike', search)]
        if flt == 'unread':
            domain.append(('is_read', '=', False))
        elif flt == 'starred':
            domain.append(('starred', '=', True))
        elif flt == 'attachments':
            domain.append(('has_attachments', '=', True))
        limit = max(1, min(int(limit or 50), 200))
        rows = self.search(domain, offset=max(int(offset or 0), 0), limit=limit + 1)
        return {
            'rows': [{
                'id': m.id, 'subject': m.subject or '', 'from': m.email_from or '', 'to': m.email_to or '',
                'preview': m.preview or '', 'date': fields.Datetime.to_string(m.date),
                'scheduled_at': fields.Datetime.to_string(m.scheduled_at) if m.scheduled_at else False,
                'is_read': m.is_read, 'starred': m.starred, 'important': m.important,
                'attachments': m.has_attachments, 'mailbox': m.mailbox_id.email, 'state': m.state,
                'is_reply': m.is_reply, 'replied': m.replied, 'direction': m.direction,
                'kind': m.nc_kind or '',
            } for m in rows[:limit]],
            'has_more': len(rows) > limit,
        }

    def action_open_in_workspace(self):
        self.ensure_one()
        return {'type': 'ir.actions.client', 'tag': 'nc_mail_workspace',
                'params': {'message_id': self.id, 'mailbox_id': self.mailbox_id.id}}

    @api.model
    def _nc_sanitize_received(self, html):
        return html_sanitize(html or '', sanitize_tags=True, sanitize_attributes=True, sanitize_style=True,
                             sanitize_form=True, strip_style=True, strip_classes=True)
