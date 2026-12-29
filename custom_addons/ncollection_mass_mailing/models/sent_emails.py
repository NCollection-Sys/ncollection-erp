# -*- coding: utf-8 -*-
"""Every e-mail this workspace sent, as ONE set: the dashboard's figures and the e-mails a card opens read it.

One row per e-mail, exactly as the Sent folder lists them:
  * ``t:<id>`` a campaign e-mail (Odoo's ``mailing.trace``; test sends excluded);
  * ``m:<id>`` an e-mail written on a Contact or a mailing contact (``mail.message`` with e-mail notifications);
  * ``w:<id>`` whatever else is in the user's own Sent folders (the mail workspace adds it: its composer, the e-mails
    of other applications, and e-mails written in an outside program such as Outlook or a webmail).
An e-mail known from two places is counted once: its Message-ID decides.

What each figure means: sent = it left; bounced = at least one address returned it; delivered = it left and no
failure came back; opened / replied = recorded for at least one recipient. ``known`` = an opening CAN be known: it
cannot for e-mails sent before the tracking existed, for one copy shared by several addresses, nor for an e-mail
written outside. Those are left out of the open rate, never counted as unread. Clicks exist for campaigns only (their
links are tracked links; the links of a personal e-mail are left as written).
"""
import re

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, email_normalize, email_split

from .dashboard import DELIVERED, OPENED, SENT, _rate

INDIVIDUAL = ('res.partner', 'mailing.contact')
STATUSES = {
    'sent': 's.sent', 'delivered': 's.delivered', 'opened': 's.opened', 'clicked': 's.clicked',
    'replied': 's.replied', 'bounced': 's.bounced', 'failed': 's.failed',
    'unread': 's.delivered AND s.known AND NOT s.opened',
    'unknown': 's.delivered AND NOT s.known AND NOT s.opened',
}
REMOTE_SRC = re.compile(r'(<img\b[^>]*?\s)src=("|\')(https?:)?//', re.I)


def block_remote_images(html):
    """Remote images are tracking beacons: shown only on demand."""
    return REMOTE_SRC.sub(r'\1data-nc-remote-src=\2\3//', html or '')


class NcSentEmails(models.AbstractModel):
    _inherit = 'ncollection.marketing.dashboard'

    # ------------------------------------------------------------------ the set
    @api.model
    def _nc_sent_track(self, message_id):
        """The recorded openings / replies of one e-mail (LATERAL, one row)."""
        return SQL("""(SELECT coalesce(bool_or(k.tracked OR k.open_datetime IS NOT NULL), FALSE) AS known,
                       coalesce(bool_or(k.failed), FALSE) AS failed,
                       coalesce(array_agg(k.email) FILTER (WHERE k.open_datetime IS NOT NULL
                                                              OR k.reply_datetime IS NOT NULL), '{}') AS openers,
                       coalesce(array_agg(k.email) FILTER (WHERE k.reply_datetime IS NOT NULL), '{}') AS repliers
                  FROM nc_email_track k WHERE k.message_id = %s)""", message_id)

    @api.model
    def _nc_sent_campaign(self, f):
        return SQL("""
            SELECT 't:' || t.id AS key, 'campaign' AS source, t.create_date AS at,
                   coalesce(t.sent_datetime, t.create_date) AS sent_on, m.subject::text AS subject,
                   CASE WHEN t.email IS NULL THEN '{}' ELSE ARRAY[t.email::text] END AS emails,
                   CASE WHEN t.model = 'mailing.contact' THEN t.res_id END AS contact_id,
                   CASE WHEN t.model = 'res.partner' THEN t.res_id END AS partner_id,
                   t.trace_status IN %(sent)s AS sent, t.trace_status IN %(delivered)s AS delivered,
                   t.trace_status = 'bounce' AS bounced, t.trace_status = 'error' AS failed,
                   t.trace_status IN ('outgoing', 'process') AS queued, t.trace_status = 'cancel' AS cancelled,
                   TRUE AS known, t.trace_status IN %(opened)s AS opened, t.trace_status = 'reply' AS replied,
                   t.links_click_datetime IS NOT NULL AS clicked,
                   CASE WHEN t.trace_status IN %(opened)s AND t.email IS NOT NULL
                        THEN ARRAY[t.email::text] ELSE '{}' END AS openers,
                   CASE WHEN t.trace_status = 'reply' AND t.email IS NOT NULL
                        THEN ARRAY[t.email::text] ELSE '{}' END AS repliers
              FROM mailing_trace t JOIN mailing_mailing m ON m.id = t.mass_mailing_id
             WHERE %(where)s""", sent=SENT, delivered=DELIVERED, opened=OPENED, where=self._nc_trace_where(f))

    @api.model
    def _nc_sent_contact_where(self):
        """What makes a ``mail.message`` (alias mm) an e-mail written on a Contact or a mailing contact."""
        return SQL("""mm.message_type IN ('comment', 'email_outgoing') AND mm.model IN %s
                      AND EXISTS (SELECT 1 FROM mail_notification x WHERE x.mail_message_id = mm.id
                                     AND x.notification_type = 'email' AND x.notification_status != 'canceled')""",
                   INDIVIDUAL)

    @api.model
    def _nc_sent_contact(self, f):
        return SQL("""
            SELECT 'm:' || mm.id, 'individual', mm.date, mm.date, mm.subject::text, n.emails,
                   CASE WHEN mm.model = 'mailing.contact' THEN mm.res_id END,
                   CASE WHEN mm.model = 'res.partner' THEN mm.res_id END,
                   n.sent, n.sent AND NOT n.bounced AND NOT k.failed, n.sent AND (n.bounced OR k.failed),
                   n.failed AND NOT n.sent, NOT n.sent AND NOT n.failed, FALSE,
                   k.known, cardinality(k.openers) > 0, cardinality(k.repliers) > 0, FALSE, k.openers, k.repliers
              FROM mail_message mm
              CROSS JOIN LATERAL (
                   SELECT bool_or(n.notification_status IN ('sent', 'bounce')) AS sent,
                          bool_or(n.notification_status = 'bounce') AS bounced,
                          bool_or(n.notification_status = 'exception') AS failed,
                          coalesce(array_agg(DISTINCT lower(coalesce(p.email_normalized, n.mail_email_address)))
                                   FILTER (WHERE coalesce(p.email_normalized, n.mail_email_address) IS NOT NULL), '{}')
                              AS emails
                     FROM mail_notification n LEFT JOIN res_partner p ON p.id = n.res_partner_id
                    WHERE n.mail_message_id = mm.id AND n.notification_type = 'email'
                      AND n.notification_status != 'canceled') n
              CROSS JOIN LATERAL %s k
             WHERE %s AND (mm.record_company_id IS NULL OR mm.record_company_id IN %s)
               AND mm.date >= %s AND mm.date < %s""", self._nc_sent_track(SQL('mm.message_id')),
                   self._nc_sent_contact_where(), f['companies'], f['ts_from'], f['ts_to'])

    @api.model
    def _nc_sent_individual(self, f):
        """The individual e-mails, one SELECT per place they are recorded in (the mail workspace adds its own)."""
        return [self._nc_sent_contact(f)]

    @api.model
    def _nc_sent(self, f):
        """The set for these filters. A campaign filter (campaign, status, owner) leaves campaign e-mails only; a
        mailing list or a tag keeps the e-mails sent to its contacts, whichever way they were sent."""
        campaign_only = f['mailing_ids'] or f['state'] or f['user_ids']
        # the first part names the columns, so it is always there
        parts = [self._nc_sent_campaign(f)]
        if f['email_source'] == 'individual':
            parts = [SQL("%s AND FALSE", parts[0])]
        if f['email_source'] != 'campaign' and not campaign_only:
            parts += self._nc_sent_individual(f)
        query = SQL(" UNION ALL ").join(parts)
        if f['list_ids'] or f['tag_ids']:
            query = SQL("""SELECT u.* FROM (%s) u WHERE u.emails && ARRAY(
                               SELECT c.email_normalized::text FROM mailing_contact c
                                WHERE c.email_normalized IS NOT NULL AND %s)""",
                        query, self._nc_contact_where(dict(f, source=False)))
        return SQL("(%s)", query)

    # ------------------------------------------------------------------ the figures
    @api.model
    def _nc_sent_figures(self):
        return SQL("""count(*) FILTER (WHERE s.sent) AS sent, count(*) FILTER (WHERE s.delivered) AS delivered,
                   count(*) FILTER (WHERE s.opened) AS opened, count(*) FILTER (WHERE s.replied) AS replied,
                   count(*) FILTER (WHERE s.clicked) AS clicked, count(*) FILTER (WHERE s.bounced) AS bounced,
                   count(*) FILTER (WHERE s.failed) AS failed, count(*) FILTER (WHERE s.cancelled) AS cancelled,
                   count(*) FILTER (WHERE s.queued) AS queued, count(*) AS expected,
                   count(*) FILTER (WHERE s.sent AND s.source = 'campaign') AS campaign_sent,
                   count(*) FILTER (WHERE s.sent AND s.source = 'individual') AS individual_sent,
                   count(*) FILTER (WHERE s.delivered AND s.source = 'campaign') AS campaign_delivered,
                   count(*) FILTER (WHERE s.source = 'campaign' AND NOT s.cancelled AND NOT s.bounced AND NOT s.failed)
                        AS click_base,
                   count(*) FILTER (WHERE s.opened OR s.known AND NOT s.cancelled AND NOT s.bounced AND NOT s.failed)
                        AS open_base,
                   count(*) FILTER (WHERE s.delivered AND NOT s.known) AS open_unknown""")

    @api.model
    def _nc_sent_rates(self, row):
        base = row['expected'] - row['cancelled']
        row.update(delivery_rate=_rate(row['delivered'], base),
                   open_rate=_rate(row['opened'], row.pop('open_base')),
                   click_rate=_rate(row['clicked'], row.pop('click_base')),
                   bounce_rate=_rate(row['bounced'], base - row['failed']))

    @api.model
    def _nc_sent_by_list(self, f, list_ids):
        """{list id: figures} of the e-mails sent to each list's contacts. An e-mail to two contacts of a list counts
        once for it; a contact of two lists counts for both."""
        if not list_ids:
            return {}
        self.env.flush_all()
        rows = self._q(SQL("""
            WITH s AS MATERIALIZED %s,
            pair AS (SELECT DISTINCT r.list_id, s.key FROM s CROSS JOIN LATERAL unnest(s.emails) AS e(email)
                       JOIN mailing_contact c ON c.email_normalized = e.email
                       JOIN mailing_subscription r ON r.contact_id = c.id WHERE r.list_id IN %s)
            SELECT l.id AS list_id, %s
              FROM mailing_list l JOIN pair ON pair.list_id = l.id JOIN s ON s.key = pair.key GROUP BY l.id""",
                           self._nc_sent(f), tuple(list_ids), self._nc_sent_figures()))
        empty = dict.fromkeys(('sent', 'delivered', 'opened', 'clicked', 'bounced', 'failed'), 0)
        empty.update(dict.fromkeys(('delivery_rate', 'open_rate', 'click_rate', 'bounce_rate')))
        found = {}
        for row in rows:
            self._nc_sent_rates(row)
            found[row.pop('list_id')] = row
        return {list_id: found.get(list_id) or dict(empty) for list_id in list_ids}

    @api.model
    def _nc_sent_kpis(self, f):
        """The cards. For campaign e-mails alone every rate is Odoo's own (mailing.mailing statistics): delivered /
        (expected - cancelled), opened and clicked / (that - bounced - failed). The open rate leaves out the e-mails
        whose opening cannot be known; the click rate is measured on campaign e-mails, the only ones with clicks."""
        row = self._q(SQL("""
            SELECT %(figures)s, (SELECT count(DISTINCT e) FROM %(set)s p, unnest(p.emails) e WHERE p.sent) AS people
              FROM %(set)s s""", figures=self._nc_sent_figures(), set=self._nc_sent(f)))[0]
        self._nc_sent_rates(row)
        row['email_source'] = f['email_source']
        if f['email_source'] == 'individual':
            row['clicked'] = None                        # no evidence can exist: "not tracked", never 0
        if row['sent'] and row['open_rate'] is None:
            row['opened'] = None
        return row

    # ------------------------------------------------------------------ the e-mails behind a card
    @api.model
    def _nc_sent_names(self, emails):
        """{address: name} from the mailing contacts, then the Contacts, the user may read."""
        names = {}
        emails = [e for e in set(emails) if e]
        for model in ('res.partner', 'mailing.contact'):
            for rec in self.env[model].search([('email_normalized', 'in', emails)], order='id desc'):
                if rec.name:
                    names[rec.email_normalized] = rec.name
        return names

    @api.model
    def nc_sent_emails(self, filters=None, status='sent', search='', offset=0, limit=50):
        """The e-mails a card counts, newest first: ``total`` is the card's own number."""
        self._nc_check()
        self.env.flush_all()
        f = self._nc_filters(filters)
        status = status if status in STATUSES else 'sent'
        # pylint: disable-next=sql-injection
        where = SQL(STATUSES[status])                    # a constant of this file, never the client's text
        search = (search or '').strip()[:200]
        if search:
            like = '%%%s%%' % search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            where = SQL("""%s AND (s.subject ILIKE %s OR array_to_string(s.emails, ' ') ILIKE %s OR EXISTS (
                               SELECT 1 FROM mailing_contact c WHERE c.name ILIKE %s
                                  AND c.email_normalized = ANY(s.emails)) OR EXISTS (
                               SELECT 1 FROM res_partner p WHERE p.name ILIKE %s
                                  AND p.email_normalized = ANY(s.emails)))""", where, like, like, like, like)
        limit = max(1, min(int(limit or 50), 200))
        rows = self._q(SQL("""
            SELECT s.key, s.source, s.sent_on, s.subject, s.emails, s.bounced OR s.failed AS failed, s.known, s.opened,
                   s.replied, s.clicked, count(*) OVER () AS total
              FROM %s s WHERE %s ORDER BY s.sent_on DESC, s.key DESC LIMIT %s OFFSET %s""",
                           self._nc_sent(f), where, limit, max(int(offset or 0), 0)))
        total = rows[0]['total'] if rows else 0
        # an e-mail on a record this user may not read stays in the count, without its subject
        mine = [int(r['key'][2:]) for r in rows if r['key'].startswith('m:')]
        readable = {m.id: m for m in self.env['mail.message'].search([('id', 'in', mine)])} if mine else {}
        names = self._nc_sent_names([e for r in rows for e in r['emails'][:3]])
        for r in rows:
            r.pop('total')
            r['sent_on'] = fields.Datetime.to_string(r['sent_on'])
            r['state'] = self._nc_state(r)
            r['names'] = [names.get(e, e) for e in r['emails'][:3]]
            r['more'] = max(len(r['emails']) - 3, 0)
            if r['key'].startswith('m:'):
                message = readable.get(int(r['key'][2:]))
                r['subject'] = (message.subject or message.record_name) if message else self.env._('(no access)')
            r['subject'] = r['subject'] or ''
            r.pop('emails')
        return {'rows': rows, 'total': total, 'status': status,
                'filters': False if f['period'] == 'all' else {
                            'date_from': fields.Date.to_string(f['date_from']),
                            'date_to': fields.Date.to_string(f['date_to'])}}

    @api.model
    def _nc_state(self, row):
        """One of ``EMAIL_STATES`` (email_tracking.py)."""
        return ('replied' if row['replied'] else 'failed' if row['failed'] else 'read' if row['opened']
                else 'unread' if row['known'] else 'sent')

    # ------------------------------------------------------------------ one e-mail: its content, then its status
    @api.model
    def nc_sent_email(self, key):
        """The e-mail as it was sent, and its status per recipient. Read AS THE USER."""
        self._nc_check()
        kind, _sep, res_id = str(key or '').partition(':')
        data = self._nc_sent_read(kind, int(res_id)) if res_id.isdigit() else None
        if not data:
            raise UserError(self.env._('This e-mail is no longer available.'))
        data['key'] = key
        data['body'] = block_remote_images(str(data['body'] or ''))
        return data

    @api.model
    def _nc_sent_read(self, kind, res_id):
        if kind == 't':
            trace = self.env['mailing.trace'].browse(res_id).exists()
            trace.check_access('read')
            if not trace or trace.is_test_trace or trace.trace_type != 'mail':
                return None
            mailing = trace.mass_mailing_id
            return {
                'subject': mailing.subject or '', 'from': mailing.email_from or '', 'to': trace.email or '', 'cc': '',
                'date': fields.Datetime.to_string(trace.sent_datetime or trace.create_date),
                'body': self._nc_campaign_body(trace), 'attachments': self._nc_sent_files(mailing.attachment_ids),
                'campaign': {'id': mailing.id, 'name': mailing.subject or ''},
                'recipients': self._nc_trace_recipients(trace)}
        if kind == 'm':
            message = self.env['mail.message'].browse(res_id).exists()
            message.check_access('read')
            notifs = message.sudo().notification_ids.filtered(
                lambda n: n.notification_type == 'email' and n.notification_status != 'canceled')
            if not notifs or message.model not in INDIVIDUAL:
                return None
            address = {n: email_normalize(n.res_partner_id.email or n.mail_email_address or '') for n in notifs}
            failed = {address[n]: n.failure_reason or '' for n in notifs
                      if n.notification_status in ('bounce', 'exception')}
            emails = [a for a in dict.fromkeys(address.values()) if a]
            return {
                'subject': message.subject or message.record_name or '', 'from': message.email_from or '',
                'to': ', '.join(emails), 'cc': '', 'date': fields.Datetime.to_string(message.date),
                'body': message.body, 'attachments': self._nc_sent_files(message.attachment_ids), 'campaign': False,
                'recipients': self._nc_recipient_states(emails, message.message_id, message.date, failed=failed)}
        return None

    @api.model
    def _nc_sent_files(self, attachments):
        return [{'id': a.id, 'name': a.name, 'size': a.file_size, 'mimetype': a.mimetype} for a in attachments]

    @api.model
    def _nc_campaign_body(self, trace):
        """What this recipient got: the queued mail while Odoo still keeps it, else the campaign rendered for them as
        Odoo's own "view in browser" does. A record the user may not read is never rendered into it."""
        mail = trace.sudo().mail_mail_id
        if mail.body_html:
            return mail.body_html
        mailing = trace.mass_mailing_id.sudo()
        record = self.env[trace.model].browse(trace.res_id).exists() if trace.model in self.env else None
        if record and record.has_access('read'):
            try:
                with self.env.cr.savepoint():
                    return mailing._render_field('body_html', record.ids, compute_lang=False,
                                                 options={'post_process': False})[record.id]
            except Exception:  # noqa: BLE001  pylint: disable=broad-except
                return mailing.body_html                 # a template that no longer renders still shows its text
        return mailing.body_html

    @api.model
    def _nc_trace_recipients(self, traces):
        to_string = fields.Datetime.to_string
        reasons = dict(traces._fields['failure_type']._description_selection(self.env))
        rows = []
        for t in traces:
            state = ('replied' if t.trace_status == 'reply' else 'failed' if t.trace_status in ('bounce', 'error')
                     else 'read' if t.trace_status == 'open' else 'unread')
            rows.append({
                'email': t.email or '', 'state': state,
                'sent_on': to_string(t.sent_datetime or t.create_date),
                'opened_on': to_string(t.open_datetime), 'clicked_on': to_string(t.links_click_datetime),
                'replied_on': to_string(t.reply_datetime),
                'reason': (t.failure_reason or reasons.get(t.failure_type) or '') if state == 'failed' else ''})
        return rows

    @api.model
    def _nc_recipient_states(self, emails, message_id, sent_on, failed=None):
        """The status of each recipient of an individual e-mail. ``failed`` = {address: reason}."""
        failed = failed or {}
        to_string = fields.Datetime.to_string
        tracks = {}
        if message_id:
            for track in self.env['nc.email.track'].sudo().search([('message_id', '=', message_id)]):
                tracks.setdefault(track.email, track)
        rows = []
        for email in emails:
            track = tracks.get(email) or self.env['nc.email.track']
            opened = track.open_datetime or track.reply_datetime
            state = self._nc_state({'replied': track.reply_datetime, 'failed': email in failed or track.failed,
                                    'opened': opened, 'known': track.tracked})
            rows.append({
                'email': email, 'state': state, 'sent_on': to_string(sent_on), 'opened_on': to_string(opened),
                'clicked_on': False, 'replied_on': to_string(track.reply_datetime),
                'reason': failed.get(email, '') if state == 'failed' else ''})
        return rows

    @api.model
    def _nc_addresses(self, *headers):
        """The bare addresses of To / Cc / Bcc headers, each once."""
        found = (email_normalize(a) for header in headers for a in email_split(header or ''))
        return list(dict.fromkeys(a for a in found if a))
