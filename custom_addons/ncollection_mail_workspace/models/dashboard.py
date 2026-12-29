"""Recent Inbox & Replies on the Email Marketing dashboard reads the SAME rows
as the Inbox (``nc.mail.message``, received, in the user's own mailboxes).
A user with no mailbox keeps the previous gateway-based feed.

Email Marketing R04 (after e3c808bb). This override used to page by 20 and to treat ``filters=None`` as "no filter":
the five-row cap and the saved filters of the base feed never applied to a tenant with a mailbox (Fresh Origin), which
is why both looked fixed in tests of the base feed and were not in production. Now:

* A: never more than five rows, decided by the server's search limit (newest first, filters applied BEFORE the limit);
* B: ``filters=None`` restores the user's saved choice and a dict saves it, through the base feed's one store
  (``res.users.settings.nc_inbox_filters``, one row per user in this database);
* C: only mail from a correspondent - the company's own sent copies are never listed, bounces / automatic replies are
  labelled as such (``nc_kind``), and "Replies" means a correspondent's reply.
"""
from odoo import api, fields, models
from odoo.tools import SQL, email_normalize
from odoo.tools.mail import email_split_tuples

from odoo.addons.ncollection_mass_mailing.models.inbox_feed import FILTER_KEYS, PAGE

PREFIX = 'w:'


class MarketingDashboardWorkspace(models.AbstractModel):
    _inherit = 'ncollection.marketing.dashboard'

    @api.model
    def _nc_clean_filters(self, filters):
        clean = super()._nc_clean_filters(filters)
        if clean.get('kind') == 'unread' or not isinstance(filters, dict):
            return clean
        if filters.get('kind') in ('bounce', 'auto'):   # the two classes only the workspace knows
            clean['kind'] = filters['kind']
        return clean

    @api.model
    def _nc_workspace_domain(self, boxes, filters):
        domain = [('mailbox_id', 'in', boxes.ids), ('direction', '=', 'in'),
                  ('folder_kind', 'not in', ('spam', 'trash', 'sent', 'drafts')),
                  ('nc_kind', '!=', 'outgoing')]
        kind = filters.get('kind')
        if kind == 'reply':
            domain.append(('nc_kind', '=', 'reply'))
        elif kind == 'new':
            domain.append(('nc_kind', 'in', ('new', False)))
        elif kind in ('bounce', 'auto'):
            domain.append(('nc_kind', '=', kind))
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
        return domain

    @api.model
    def nc_inbox_feed(self, filters=None):
        self._nc_check()
        boxes = self.env['nc.mail.mailbox']._nc_my_mailboxes()
        if not boxes:
            return super().nc_inbox_feed(filters)
        settings = self._nc_inbox_settings()
        if filters is None:
            filters = self._nc_clean_filters(settings.nc_inbox_filters or {})
        else:
            filters = self._nc_clean_filters(filters)
            if filters != (settings.nc_inbox_filters or {}):
                settings.nc_inbox_filters = filters
        if filters.get('mailbox') and filters['mailbox'] not in boxes.mapped('email'):
            filters.pop('mailbox')   # a mailbox the user left: never a filter on someone else's mailbox
        msgs = self.env['nc.mail.message'].search(self._nc_workspace_domain(boxes, filters),
                                                  order='date desc, id desc', limit=PAGE + 1)
        rows = []
        for m in msgs[:PAGE]:
            name, addr = (email_split_tuples(m.email_from or '') or [('', '')])[0]
            rows.append({
                'id': PREFIX + str(m.id),
                'sender_name': m.partner_id.display_name or name or addr or m.email_from or '',
                'sender_email': email_normalize(addr or '') or addr or '',
                'subject': m.subject or '', 'mailbox': m.mailbox_id.email,
                'date': fields.Datetime.to_string(m.date), 'is_reply': m.nc_kind == 'reply',
                'kind': m.nc_kind or 'new',
                'unread': not m.is_read, 'read_known': True, 'preview': (m.preview or '')[:160],
                'model': 'nc.mail.message', 'res_id': m.id, 'record_name': m.mailbox_id.name,
            })
        return {
            'rows': rows, 'offset': 0, 'has_more': len(msgs) > PAGE,
            'mailboxes': sorted(boxes.mapped('email')),
            'inbound_configured': any(b._nc_is_connected() for b in boxes),
            'filters': {key: filters.get(key, '') for key in FILTER_KEYS},
            'kinds': ['bounce', 'auto'],
        }

    @api.model
    def nc_open_message(self, message_id):
        if isinstance(message_id, str) and message_id.startswith(PREFIX):
            self._nc_check()
            msg = self.env['nc.mail.message'].browse(int(message_id[len(PREFIX):])).exists()
            msg.check_access('read')
            return msg.action_open_in_workspace()
        return super().nc_open_message(message_id)


class MarketingDashboardWorkspaceStats(models.AbstractModel):
    _inherit = 'ncollection.marketing.dashboard'

    @api.model
    def _nc_sent_individual(self, f):
        """The rest of the user's own Sent folders: the composer's e-mails, those of other applications, and e-mails
        written outside (the provider's Sent folder). Only the mailboxes this user is a member of. An e-mail already
        counted as a campaign's or a Contact's (the same Message-ID) is left to that row; campaign rows without a trace
        are test sends, which are never counted."""
        parts = super()._nc_sent_individual(f)
        boxes = self.env['nc.mail.mailbox']._nc_my_mailboxes()
        if boxes:
            parts.append(SQL("""
                SELECT 'w:' || w.id, 'individual', w.date, w.date, w.subject::text, a.emails, NULL::int, w.partner_id,
                       w.state != 'failed', w.state != 'failed' AND NOT x.bounced, w.state != 'failed' AND x.bounced,
                       w.state = 'failed', FALSE, FALSE,
                       k.known, cardinality(k.openers) > 0, cardinality(k.repliers) > 0, FALSE, k.openers, k.repliers
                  FROM nc_mail_message w
                  CROSS JOIN LATERAL (SELECT coalesce(array_agg(DISTINCT lower(r[1])), '{}') AS emails
                       FROM regexp_matches(concat_ws(',', w.email_to, w.email_cc, w.email_bcc),
                                           '[^[:space:]<>,;"()]+@[^[:space:]<>,;"()]+', 'g') r) a
                  CROSS JOIN LATERAL %s k
                  CROSS JOIN LATERAL (SELECT coalesce(w.nc_bounced, FALSE) OR k.failed AS bounced) x
                 WHERE w.mailbox_id IN %s AND w.date >= %s AND w.date < %s AND w.nc_duplicate IS NOT TRUE
                   AND (w.direction = 'out' AND w.state IN ('sent', 'failed')
                         AND w.nc_origin IS DISTINCT FROM 'campaign'
                        OR w.direction = 'in' AND w.folder_kind = 'sent')
                   AND (w.direction = 'in' OR w.state = 'failed' OR cardinality(a.emails) > 0)
                   AND NOT EXISTS (SELECT 1 FROM mailing_trace t WHERE t.message_id = w.message_id)
                   AND NOT EXISTS (SELECT 1 FROM mail_message mm WHERE mm.message_id = w.message_id AND %s)""",
                             self._nc_sent_track(SQL('w.message_id')), tuple(boxes.ids), f['ts_from'], f['ts_to'],
                             self._nc_sent_contact_where()))
        return parts

    @api.model
    def _nc_sent_read(self, kind, res_id):
        Message = self.env['nc.mail.message']
        if kind == 'w':
            row = Message.browse(res_id).exists()
            row.check_access('read')
            return row._nc_sent_values() if row and row._nc_is_sent() else None
        data = super()._nc_sent_read(kind, res_id)
        if data and kind == 'm':
            # the Sent folder keeps the e-mail as it left (with its letterhead); the contact's history only its text
            message_id = self.env['mail.message'].browse(res_id).message_id
            row = message_id and Message.search([
                ('message_id', '=', message_id), ('direction', '=', 'out'), ('body_html', '!=', False)], limit=1)
            if row:
                data['body'] = row.body_html
        return data
