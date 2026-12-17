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
from odoo.tools import email_normalize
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
    def _nc_individual_stats(self, f):
        """REQ-05: e-mails written in the workspace composer are individual e-mails too (they create no
        ``mail.notification``, so nothing is counted twice). Read AS THE USER: the mailbox record rules decide which
        mailboxes count. One per recipient, like Odoo's notifications; a proven bounce counts as bounced."""
        stats = super()._nc_individual_stats(f)
        if f['mailing_ids'] or f['list_ids'] or f['state'] or f['user_ids'] or f['tag_ids']:
            return stats
        rows = self.env['nc.mail.message'].search([
            ('direction', '=', 'out'), ('nc_origin', '=', 'workspace'), ('state', 'in', ('sent', 'failed')),
            ('date', '>=', f['ts_from']), ('date', '<', f['ts_to']),
            ('company_id', 'in', list(f['companies']) + [False])])
        for msg in rows:
            n = len(msg._nc_recipients()) or 1
            if msg.state == 'failed':
                stats['failed'] += n
            else:
                stats['sent'] += n
                if msg.nc_bounced:
                    stats['bounced'] += 1
        return stats
