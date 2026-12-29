# -*- coding: utf-8 -*-
"""Every message sent or received, and the queue.

A message leaves only after the transaction that wrote it is committed. The attempt is committed before Meta is
called and the answer after it, each message on its own, so a crash can never send one twice. When it is not known
whether Meta got it (no answer in time, or the server stopped in the middle) it is marked failed and never repeated by
itself."""
import json
import logging
from datetime import timedelta

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import UserError
from odoo.modules.registry import Registry
from odoo.tools import split_every

from ..lib.graph import GraphError
from .phone import wa_number

_logger = logging.getLogger(__name__)

STATES = [('outgoing', 'In Queue'), ('sent', 'Sent'), ('delivered', 'Delivered'), ('read', 'Read'),
          ('replied', 'Replied'), ('received', 'Received'), ('error', 'Failed'), ('bounced', 'Bounced'),
          ('cancel', 'Cancelled')]
RANK = {'outgoing': 0, 'sent': 1, 'delivered': 2, 'read': 3, 'replied': 4}
FAILURES = [('account', 'Account Error'), ('blocklist', 'Blocklisted Phone Number'), ('network', 'Network Error'),
            ('window', 'The conversation is closed'), ('phone', 'Wrong Number Format'),
            ('template', 'Template Refused'), ('file', 'File Not Accepted'), ('rate', 'Sending Limit Reached'),
            ('unknown', 'Unknown Error')]
_FAILURE_OF = {'account': 'account', 'template': 'template', 'phone': 'phone', 'blocked': 'blocklist',
               'window': 'window', 'rate': 'rate', 'temporary': 'network', 'network': 'network'}
DIRECT = 5              # up to this many go at once after the commit; more than that is the queue's work
BATCH = 80
MAX_TRIES = 5
CUT_OFF = 30             # minutes after which an attempt without an answer is given up
# what WhatsApp takes, and how large
MB = 1024 * 1024
FILES = {
    'image': ({'image/jpeg', 'image/png'}, 5 * MB),
    'sticker': ({'image/webp'}, 500 * 1024),
    'video': ({'video/mp4', 'video/3gpp'}, 16 * MB),
    'audio': ({'audio/aac', 'audio/amr', 'audio/mpeg', 'audio/mp3', 'audio/mp4', 'audio/ogg'}, 16 * MB),
    'document': ({
        'text/plain', 'application/pdf', 'application/msword', 'application/vnd.ms-excel',
        'application/vnd.ms-powerpoint', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'application/vnd.openxmlformats-officedocument.presentationml.presentation'}, 100 * MB),
}


def file_kind(attachment):
    """image, video, audio, sticker, document, or None when WhatsApp does not take that file."""
    for kind, (types, limit) in FILES.items():
        if attachment.mimetype in types and (attachment.file_size or 0) <= limit:
            return kind
    return None


class WhatsappMessage(models.Model):
    _name = 'ncollection.whatsapp.message'
    _description = 'WhatsApp Message'
    _order = 'id desc'
    _rec_name = 'number'

    number = fields.Char(string='Sent to', index=True, help="For a message received: who wrote it.")
    message_type = fields.Selection([('outbound', 'Outbound'), ('inbound', 'Inbound')], required=True,
                                    default='outbound')
    state = fields.Selection(STATES, required=True, default='outgoing', index=True)
    failure_type = fields.Selection(FAILURES)
    failure_reason = fields.Char()
    template_id = fields.Many2one('ncollection.whatsapp.template', ondelete='set null', index='btree_not_null')
    interactive_id = fields.Many2one('ncollection.whatsapp.interactive', ondelete='set null')
    account_id = fields.Many2one('ncollection.whatsapp.account', ondelete='cascade', index=True)
    company_ids = fields.Many2many(related='account_id.company_ids', related_sudo=True)
    partner_id = fields.Many2one('res.partner', ondelete='set null', index='btree_not_null')
    msg_uid = fields.Char(string='WhatsApp Message ID', readonly=True, copy=False)
    mail_message_id = fields.Many2one('mail.message', ondelete='set null', index='btree_not_null')
    body = fields.Html(related='mail_message_id.body', string='Message', related_sudo=True)
    parent_id = fields.Many2one('ncollection.whatsapp.message', string='Response To', ondelete='set null',
                                index='btree_not_null')
    attachment_id = fields.Many2one('ir.attachment', ondelete='set null', groups='base.group_system')
    payload = fields.Text(groups='base.group_system')
    tries = fields.Integer(default=0, groups='base.group_system')
    retry_after = fields.Datetime(groups='base.group_system')
    read_pending = fields.Boolean(groups='base.group_system')
    # set and committed before Meta is called: a message still in the queue with it was cut off in the middle
    attempt_at = fields.Datetime(groups='base.group_system')

    _msg_uid_unique = models.UniqueIndex("(msg_uid) WHERE msg_uid IS NOT NULL", "This message is already recorded.")
    _queue_idx = models.Index("(id) WHERE state = 'outgoing'")

    # ------------------------------------------------------------ making one
    @api.model
    def _nc_queue(self, account, number, payload, mail_message, **values):
        """One outbound message. A number that is missing or blocked is recorded as such and never sent."""
        state = {}
        if not number:
            state = {'state': 'error', 'failure_type': 'phone'}
        elif self.env['ncollection.whatsapp.blocklist']._nc_blocked(account, [number]):
            state = {'state': 'cancel', 'failure_type': 'blocklist'}
        return self.sudo().create({
            'account_id': account.id, 'number': number or values.pop('raw_number', False),
            'payload': json.dumps(payload),
            'mail_message_id': mail_message.id, **{k: v for k, v in values.items() if k != 'raw_number'}, **state})

    def _nc_dispatch(self, by_queue=False):
        """Send after the commit: a few at once, many through the queue."""
        waiting = self.filtered(lambda m: m.state == 'outgoing')
        if not waiting:
            return
        if by_queue or len(waiting) > DIRECT:
            self.env.ref('ncollection_whatsapp.cron_send_queue').sudo()._trigger()
            return
        ids, dbname = waiting.ids, self.env.cr.dbname

        @self.env.cr.postcommit.add
        def send():
            try:
                with Registry(dbname).cursor() as cr:
                    api.Environment(cr, SUPERUSER_ID, {})['ncollection.whatsapp.message'].browse(ids)._nc_send(True)
            except Exception:       # noqa: BLE001  the message stays in the queue; the page must not fail for it
                _logger.exception("whatsapp: sending after the commit failed; the queue will take it")

    # ------------------------------------------------------------ sending
    def _nc_send(self, commit=False):
        for message in self.sudo():
            message.flush_recordset()
            self.env.cr.execute("SELECT id FROM ncollection_whatsapp_message WHERE id = %s AND state = 'outgoing' "
                                "AND attempt_at IS NULL FOR UPDATE SKIP LOCKED", [message.id])
            if not self.env.cr.fetchone():
                continue
            message.invalidate_recordset()
            message.attempt_at = fields.Datetime.now()
            if commit:
                # see the head of this file
                self.env.cr.commit()  # pylint: disable=invalid-commit
            message._nc_send_one()
            if commit:
                self.env.cr.commit()        # pylint: disable=invalid-commit

    def _nc_close_cut_off(self):
        """Messages whose sending stopped in the middle: whether Meta got them is unknown, so none is repeated."""
        cut = self.sudo().search([('state', '=', 'outgoing'),
                                  ('attempt_at', '<', fields.Datetime.now() - timedelta(minutes=CUT_OFF))])
        cut._nc_set_state('error', failure_type='network', failure_reason=self.env._(
            "Sending was interrupted, so it is not known whether the message arrived. Ask the customer before "
            "sending it again."))

    def _nc_send_one(self):
        self.ensure_one()
        account = self.account_id
        try:
            client = account._nc_client()
            payload = json.loads(self.payload or '{}')
            if self.attachment_id:
                content = self.attachment_id.raw or b''
                media = client.upload(self.attachment_id.name, self.attachment_id.mimetype, content)
                payload = _with_media(payload, media)
            uid, _contact = client.send(self.number, payload)
        except GraphError as error:
            self._nc_failed(account, error)
            return
        except UserError as error:
            self._nc_set_state('error', failure_type='account', failure_reason=str(error)[:500])
            return
        self.msg_uid = uid
        self._nc_set_state('sent')
        if client.test:
            self._nc_set_state('delivered')

    def _nc_failed(self, account, error):
        reason = account._nc_error(error)[:500]
        if error.kind in ('rate', 'temporary') and not error.unsure and self.tries < MAX_TRIES:
            self.write({'tries': self.tries + 1, 'attempt_at': False, 'failure_reason': reason,
                        'retry_after': fields.Datetime.now() + timedelta(minutes=2 ** self.tries * 5)})
            self.env.ref('ncollection_whatsapp.cron_send_queue').sudo()._trigger(self.retry_after)
            return
        _logger.info("whatsapp: message %s was refused (%s %s)", self.id, error.kind, error.code)
        self._nc_set_state('error', failure_type=_FAILURE_OF.get(error.kind, 'unknown'), failure_reason=reason)
        if error.kind == 'account' and error.code == 190 and account.state == 'connected':
            account.state = 'disconnected'
            account.message_post(body=reason)

    def _nc_failed_later(self, error):
        """Meta accepted the message, then could not deliver it."""
        self._nc_set_state('error', failure_type=_FAILURE_OF.get(error.kind, 'unknown'),
                           failure_reason=self.account_id._nc_error(error)[:500])

    def _nc_set_state(self, state, **values):
        """Updates of Meta arrive in any order: one never takes a message back."""
        changed = self.browse()
        for message in self.sudo():
            if state in RANK and message.state in RANK and RANK[state] <= RANK[message.state]:
                continue
            if state in RANK and message.state in ('received', 'cancel'):
                continue
            if state in ('error', 'bounced') and RANK.get(message.state, 0) >= RANK['delivered']:
                continue
            clean = {'failure_type': False, 'failure_reason': False} if state in RANK else {}
            message.write({'state': state, **clean, **values})
            changed |= message
        changed._nc_tell()

    def _nc_tell(self):
        """The icon beside the message, in the document's history and in Discuss."""
        status = {'outgoing': 'ready', 'sent': 'pending', 'delivered': 'sent', 'read': 'sent', 'replied': 'sent',
                  'error': 'exception', 'bounced': 'bounce', 'cancel': 'canceled'}
        for message in self.filtered('mail_message_id'):
            mail = message.mail_message_id
            if mail.model == 'discuss.channel':
                mail._nc_wa_push()
                continue
            notification = mail.notification_ids.filtered(lambda n, m=message: n.nc_wa_message_id == m)
            notification.write({'notification_status': status.get(message.state, 'sent'),
                                'failure_type': f'nc_wa_{message.failure_type}' if message.failure_type else False,
                                'failure_reason': message.failure_reason})
            mail._notify_message_notification_update()

    # ------------------------------------------------------------ queue
    @api.model
    def _cron_send_queue(self):
        if not self.env['ncollection.whatsapp.account']._nc_licensed():
            return
        self._nc_close_cut_off()
        self._nc_send_reads()
        domain = [('state', '=', 'outgoing'), ('attempt_at', '=', False), '|', ('retry_after', '=', False),
                  ('retry_after', '<=', fields.Datetime.now())]
        cron = self.env['ir.cron']
        ids = self.sudo().search(domain, order='id', limit=BATCH * 10).ids
        cron._commit_progress(remaining=len(ids))
        for batch in split_every(BATCH, ids):
            for one in self.browse(batch):
                one._nc_send(commit=True)
                if not cron._commit_progress(1):
                    self.env.ref('ncollection_whatsapp.cron_send_queue')._trigger()
                    return

    def _nc_send_reads(self):
        """Blue ticks for the customer, once somebody here has seen the message."""
        for message in self.sudo().search([('read_pending', '=', True)], limit=200):
            message.read_pending = False
            try:
                message.account_id._nc_client().mark_read(message.msg_uid)
            except (GraphError, UserError) as error:
                _logger.info("whatsapp: message %s could not be marked as read (%s)", message.id, error)
            self.env['ir.cron']._commit_progress()

    # ------------------------------------------------------------ buttons
    def _nc_check_manager(self):
        self.check_access('read')
        if not self.env.user.has_group('ncollection_whatsapp.group_admin'):
            raise UserError(self.env._("Only a WhatsApp administrator can do this."))

    def action_retry(self):
        self._nc_check_manager()
        again = self.sudo().filtered(lambda m: m.message_type == 'outbound' and m.state in ('error', 'bounced')
                                     and m.payload)
        for message in again:
            number = wa_number(self.env, message.number, message.partner_id.country_id)
            if not number:
                raise UserError(self.env._("%s is not a phone number in the international format.",
                                           message.number or '-'))
            message.write({'state': 'outgoing', 'failure_type': False, 'failure_reason': False, 'tries': 0,
                           'retry_after': False, 'attempt_at': False, 'number': number, 'msg_uid': False})
        again._nc_tell()
        again._nc_dispatch()

    def action_cancel(self):
        self._nc_check_manager()
        self.sudo().filtered(lambda m: m.state == 'outgoing')._nc_set_state('cancel')

    def action_open_document(self):
        self.ensure_one()
        mail = self.sudo().mail_message_id
        if not mail.model or not mail.res_id:
            raise UserError(self.env._("This message has no document."))
        if mail.model == 'discuss.channel':
            return {'type': 'ir.actions.client', 'tag': 'mail.action_discuss',
                    'params': {'active_id': mail.res_id}, 'context': {'active_id': mail.res_id}}
        return {'type': 'ir.actions.act_window', 'res_model': mail.model, 'res_id': mail.res_id, 'view_mode': 'form',
                'views': [(False, 'form')]}


def _with_media(value, media):
    if isinstance(value, dict):
        return {k: _with_media(v, media) for k, v in value.items()}
    if isinstance(value, list):
        return [_with_media(v, media) for v in value]
    return media if value == '@media' else value
