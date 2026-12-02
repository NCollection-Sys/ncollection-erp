# -*- coding: utf-8 -*-
"""Requirement 08 (after cc4d89f0): "Recent Incoming Emails & Replies" on the Email Marketing dashboard.

Only REAL incoming e-mails: ``mail.message`` of type ``email`` that Odoo's mail gateway received (it records the
original To in ``incoming_email_to``); never outgoing mails, counters or campaign statistics. Read as the user, so
Odoo's own message access rules decide what is listed (one tenant = one database; nothing else is reachable).

* Receiving mailbox: the first To / Cc address that is one of the workspace's incoming mailboxes (incoming mail
  servers' logins, mail aliases); else the first To address.
* Reply: the message answers an earlier one (``parent_id``); otherwise a new e-mail.
* Read / unread: the current user's own notification for it.
* One e-mail = one row: a message routed to several records shares its Message-ID; only the newest copy is listed.
* Setup status: no active incoming mail server means "inbound mail not configured", never "no replies".
"""
from datetime import datetime, time

from odoo import api, fields, models
from odoo.tools import email_normalize
from odoo.tools.mail import email_split_tuples

PAGE = 20


class MarketingDashboardInbox(models.AbstractModel):
    _inherit = 'ncollection.marketing.dashboard'

    @api.model
    def _nc_mailboxes(self):
        """Known incoming mailbox addresses (lowercase)."""
        boxes = set()
        if 'fetchmail.server' in self.env:
            for server in self.env['fetchmail.server'].sudo().search([('state', '=', 'done')]):
                address = email_normalize(server.user or '')
                if address:
                    boxes.add(address)
        for alias in self.env['mail.alias'].sudo().search([('alias_name', '!=', False)], limit=500):
            address = email_normalize(alias.display_name or '')
            if address:
                boxes.add(address)
        return boxes

    @api.model
    def _nc_mailbox_of(self, message, boxes):
        addresses = [email_normalize(a) for _n, a in email_split_tuples(
            ', '.join(filter(None, [message.incoming_email_to or '', message.incoming_email_cc or ''])))]
        addresses = [a for a in addresses if a]
        return next((a for a in addresses if a in boxes), addresses[0] if addresses else '')

    @api.model
    def nc_inbox_feed(self, filters=None):
        self._nc_check()
        filters = filters or {}
        domain = [('message_type', '=', 'email'), ('incoming_email_to', '!=', False)]
        kind = filters.get('kind')
        if kind == 'reply':
            domain.append(('parent_id', '!=', False))
        elif kind == 'new':
            domain.append(('parent_id', '=', False))
        elif kind == 'unread':
            domain.append(('needaction', '=', True))
        for key, op in (('date_from', '>='), ('date_to', '<=')):
            if filters.get(key):
                day = fields.Date.to_date(filters[key])
                domain.append(('date', op, datetime.combine(day, time.min if op == '>=' else time.max)))
        mailbox = email_normalize(filters.get('mailbox') or '')
        if mailbox:
            domain += ['|', ('incoming_email_to', 'ilike', mailbox), ('incoming_email_cc', 'ilike', mailbox)]
        offset = max(int(filters.get('offset') or 0), 0)
        Message = self.env['mail.message']
        messages = Message.search(domain, order='date desc, id desc', offset=offset, limit=PAGE * 3)
        boxes = self._nc_mailboxes()
        uid_partner = self.env.user.partner_id
        rows, seen = [], set()
        for message in messages:
            key = message.message_id or message.id
            if key in seen:
                continue
            seen.add(key)
            notif = message.notification_ids.filtered(lambda n: n.res_partner_id == uid_partner)[:1]
            rows.append({
                'id': message.id,
                'sender_name': message.author_id.display_name or (email_split_tuples(message.email_from or '')
                                                                   or [('', '')])[0][0] or message.email_from,
                'sender_email': email_normalize(message.email_from or '') or message.email_from or '',
                'subject': message.subject or message.record_name or '',
                'mailbox': self._nc_mailbox_of(message, boxes),
                'date': fields.Datetime.to_string(message.date),
                'is_reply': bool(message.parent_id),
                'unread': bool(notif and not notif.is_read),
                'read_known': bool(notif),
                'preview': (message.preview or '')[:160],
                'model': message.model, 'res_id': message.res_id, 'record_name': message.record_name or '',
            })
            if len(rows) >= PAGE:
                break
        servers = self.env['fetchmail.server'].sudo().search_count([('state', '=', 'done')]) \
            if 'fetchmail.server' in self.env else 0
        return {
            'rows': rows, 'offset': offset, 'has_more': len(messages) >= PAGE * 3 or len(rows) >= PAGE,
            'mailboxes': sorted(boxes), 'inbound_configured': bool(servers),
        }

    @api.model
    def nc_open_message(self, message_id):
        """The record the message belongs to (its thread), opened as the user; the message itself when none."""
        self._nc_check()
        message = self.env['mail.message'].browse(int(message_id)).exists()
        message.check_access('read')
        if message.model and message.res_id and message.model in self.env:
            return {'type': 'ir.actions.act_window', 'res_model': message.model, 'res_id': message.res_id,
                    'views': [(False, 'form')], 'target': 'current'}
        return {'type': 'ir.actions.act_window', 'res_model': 'mail.message', 'res_id': message.id,
                'views': [(False, 'form')], 'target': 'new'}
