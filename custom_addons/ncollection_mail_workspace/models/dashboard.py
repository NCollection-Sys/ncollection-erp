"""Recent Inbox & Replies on the Email Marketing dashboard reads the SAME rows
as the Inbox (``nc.mail.message``, received, in the user's own mailboxes).
A user with no mailbox keeps the previous gateway-based feed."""
from odoo import api, fields, models
from odoo.tools import email_normalize
from odoo.tools.mail import email_split_tuples

PREFIX = 'w:'
PAGE = 20


class MarketingDashboardWorkspace(models.AbstractModel):
    _inherit = 'ncollection.marketing.dashboard'

    @api.model
    def nc_inbox_feed(self, filters=None):
        self._nc_check()
        boxes = self.env['nc.mail.mailbox']._nc_my_mailboxes()
        if not boxes:
            return super().nc_inbox_feed(filters)
        filters = filters or {}
        domain = [('mailbox_id', 'in', boxes.ids), ('direction', '=', 'in'),
                  ('folder_kind', 'not in', ('spam', 'trash'))]
        kind = filters.get('kind')
        if kind == 'reply':
            domain.append(('is_reply', '=', True))
        elif kind == 'new':
            domain.append(('is_reply', '=', False))
        elif kind == 'unread':
            domain.append(('is_read', '=', False))
        for key, op in (('date_from', '>='), ('date_to', '<=')):
            if filters.get(key):
                day = fields.Date.to_date(filters[key])
                domain.append(('date', op, fields.Datetime.to_string(
                    fields.Datetime.start_of(day, 'day') if op == '>=' else fields.Datetime.end_of(day, 'day'))))
        mailbox = email_normalize(filters.get('mailbox') or '')
        if mailbox:
            domain.append(('mailbox_id.email', '=', mailbox))
        offset = max(int(filters.get('offset') or 0), 0)
        msgs = self.env['nc.mail.message'].search(domain, offset=offset, limit=PAGE + 1)
        rows = []
        for m in msgs[:PAGE]:
            name, addr = (email_split_tuples(m.email_from or '') or [('', '')])[0]
            rows.append({
                'id': PREFIX + str(m.id),
                'sender_name': m.partner_id.display_name or name or addr or m.email_from or '',
                'sender_email': email_normalize(addr or '') or addr or '',
                'subject': m.subject or '', 'mailbox': m.mailbox_id.email,
                'date': fields.Datetime.to_string(m.date), 'is_reply': m.is_reply,
                'unread': not m.is_read, 'read_known': True, 'preview': (m.preview or '')[:160],
                'model': 'nc.mail.message', 'res_id': m.id, 'record_name': m.mailbox_id.name,
            })
        return {
            'rows': rows, 'offset': offset, 'has_more': len(msgs) > PAGE,
            'mailboxes': sorted(boxes.mapped('email')),
            'inbound_configured': any(b._nc_is_connected() for b in boxes),
        }

    @api.model
    def nc_open_message(self, message_id):
        if isinstance(message_id, str) and message_id.startswith(PREFIX):
            self._nc_check()
            msg = self.env['nc.mail.message'].browse(int(message_id[len(PREFIX):])).exists()
            msg.check_access('read')
            return msg.action_open_in_workspace()
        return super().nc_open_message(message_id)
