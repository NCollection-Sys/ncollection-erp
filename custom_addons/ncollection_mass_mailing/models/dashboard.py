# -*- coding: utf-8 -*-
"""Email Marketing dashboard: every number from the database's own records, aggregated server-side, bounded.

Definitions (also on the page, TENANT_EMAIL_MARKETING.md):
  * Sent       = traces Odoo handed to the mail server (status Sent, Delivered, Opened, Replied or Bounced).
  * Delivered  = Delivered + Opened + Replied (Odoo's own "delivered").  Delivery rate = Delivered / Sent.
  * Opened     = Opened + Replied (a tracking pixel was loaded: an image load, NOT a guaranteed human read; blocked
                 images are never counted).  Open rate = Opened / Delivered.
  * Clicked    = traces with a recorded link click.  Click rate = Clicked / Delivered.
  * Bounced    = Bounced.  Bounce rate = Bounced / Sent.   Failed = Exception.   Cancelled = not sent by rule
                 (blacklisted, opted out, duplicate, invalid email).
  * Unsubscribed = list opt-outs recorded in the period.   Unsubscribe rate = Unsubscribed / Delivered.
  * Contacted  = a trace that was actually SENT to that email (being on a list is not being contacted). People =
                 distinct emails; companies = distinct company of the mailing contact (linked contact's company first).
A rate whose denominator is 0 is returned as null ("not available"), never as 0.

Access: only an Email Marketing user (the menu's own group, checked here again). One tenant = one database, so
nothing of another tenant is reachable; no result is cached across users or databases. Test traces are excluded.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import SQL

SENT = ('pending', 'sent', 'open', 'reply', 'bounce')
DELIVERED = ('sent', 'open', 'reply')
OPENED = ('open', 'reply')
GROUPS = {'day': 'day', 'week': 'week', 'month': 'month'}
TOP = 8


def _rate(num, den):
    return round(100.0 * num / den, 1) if den else None


class NcMarketingDashboard(models.AbstractModel):
    _name = 'ncollection.marketing.dashboard'
    _description = 'Email Marketing Dashboard'

    @api.model
    def _nc_check(self):
        if not self.env.user.has_group('mass_mailing.group_mass_mailing_user'):
            raise AccessError(self.env._("Only Email Marketing users can open the marketing dashboard."))

    # ------------------------------------------------------------------ filters
    @api.model
    def _nc_filters(self, filters):
        filters = filters or {}
        today = fields.Date.context_today(self)
        preset = filters.get('period') or 'last_30'
        if preset == 'custom' and filters.get('date_from') and filters.get('date_to'):
            date_from = fields.Date.to_date(filters['date_from'])
            date_to = fields.Date.to_date(filters['date_to'])
        elif preset == 'today':
            date_from = date_to = today
        elif preset == 'last_7':
            date_from, date_to = today - timedelta(days=6), today
        elif preset == 'this_month':
            date_from, date_to = today.replace(day=1), today
        elif preset == 'last_month':
            last = today.replace(day=1) - timedelta(days=1)
            date_from, date_to = last.replace(day=1), last
        elif preset == 'this_year':
            date_from, date_to = today.replace(month=1, day=1), today
        else:
            preset = 'last_30'
            date_from, date_to = today - timedelta(days=29), today
        if date_to < date_from:
            date_from, date_to = date_to, date_from
        if (date_to - date_from).days > 3660:
            date_from = date_to - timedelta(days=3660)
        ints = lambda key: [int(x) for x in (filters.get(key) or []) if str(x).isdigit()][:200]  # noqa: E731
        state = filters.get('state') if filters.get('state') in ('draft', 'in_queue', 'sending', 'done') else False
        source = filters.get('source') if filters.get('source') in (
            'manual', 'import', 'contacts', 'crm', 'none') else False
        span = (date_to - date_from).days
        group = filters.get('group') if filters.get('group') in GROUPS else (
            'day' if span <= 45 else 'week' if span <= 200 else 'month')
        return dict(period=preset, date_from=date_from, date_to=date_to, mailing_ids=ints('mailing_ids'),
                    list_ids=ints('list_ids'), user_ids=ints('user_ids'), tag_ids=ints('tag_ids'), state=state,
                    source=source, group=group)

    @api.model
    def _nc_mailing_where(self, f, alias='m'):
        """Mailings in scope (the campaign-side filters)."""
        clauses = [SQL("%s.mailing_type = 'mail'", SQL.identifier(alias))]
        if f['mailing_ids']:
            clauses.append(SQL("%s.id IN %s", SQL.identifier(alias), tuple(f['mailing_ids'])))
        if f['state']:
            clauses.append(SQL("%s.state = %s", SQL.identifier(alias), f['state']))
        if f['user_ids']:
            clauses.append(SQL("%s.user_id IN %s", SQL.identifier(alias), tuple(f['user_ids'])))
        if f['list_ids']:
            clauses.append(SQL("EXISTS (SELECT 1 FROM mail_mass_mailing_list_rel r WHERE r.mailing_mailing_id = %s.id"
                               " AND r.mailing_list_id IN %s)", SQL.identifier(alias), tuple(f['list_ids'])))
        return SQL(" AND ").join(clauses)

    @api.model
    def _nc_trace_where(self, f):
        return SQL("t.is_test_trace IS NOT TRUE AND t.create_date::date BETWEEN %s AND %s AND %s",
                   f['date_from'], f['date_to'], self._nc_mailing_where(f))

    @api.model
    def _nc_contact_where(self, f, alias='c'):
        clauses = [SQL("TRUE")]
        if f['list_ids']:
            clauses.append(SQL("EXISTS (SELECT 1 FROM mailing_subscription s WHERE s.contact_id = %s.id AND "
                               "s.list_id IN %s)", SQL.identifier(alias), tuple(f['list_ids'])))
        if f['source'] == 'none':
            clauses.append(SQL("%s.nc_source IS NULL", SQL.identifier(alias)))
        elif f['source']:
            clauses.append(SQL("%s.nc_source = %s", SQL.identifier(alias), f['source']))
        if f['tag_ids']:
            clauses.append(SQL("EXISTS (SELECT 1 FROM mailing_contact_res_partner_category_rel g WHERE "
                               "g.mailing_contact_id = %s.id AND g.res_partner_category_id IN %s)",
                               SQL.identifier(alias), tuple(f['tag_ids'])))
        return SQL(" AND ").join(clauses)

    def _q(self, query):
        self.env.cr.execute(query)
        return self.env.cr.dictfetchall()

    # ------------------------------------------------------------------ the page
    @api.model
    def nc_dashboard_data(self, filters=None):
        self._nc_check()
        self.env.flush_all()
        f = self._nc_filters(filters)
        tw = self._nc_trace_where(f)
        contact_join = SQL("JOIN mailing_mailing m ON m.id = t.mass_mailing_id")
        # ---- delivery & engagement (one pass over the period's traces)
        row = self._q(SQL("""
            SELECT count(*) FILTER (WHERE t.trace_status IN %s) AS sent,
                   count(*) FILTER (WHERE t.trace_status IN %s) AS delivered,
                   count(*) FILTER (WHERE t.trace_status IN %s) AS opened,
                   count(*) FILTER (WHERE t.trace_status = 'reply') AS replied,
                   count(*) FILTER (WHERE t.links_click_datetime IS NOT NULL) AS clicked,
                   count(*) FILTER (WHERE t.trace_status = 'bounce') AS bounced,
                   count(*) FILTER (WHERE t.trace_status = 'error') AS failed,
                   count(*) FILTER (WHERE t.trace_status = 'cancel') AS cancelled,
                   count(*) FILTER (WHERE t.trace_status IN ('outgoing', 'process')) AS queued,
                   count(DISTINCT t.email) FILTER (WHERE t.trace_status IN %s) AS people
              FROM mailing_trace t %s WHERE %s""", SENT, DELIVERED, OPENED, SENT, contact_join, tw))[0]
        unsub = self._q(SQL("""
            SELECT count(*) AS n FROM mailing_subscription s
             WHERE s.opt_out AND s.opt_out_datetime::date BETWEEN %s AND %s %s""",
                            f['date_from'], f['date_to'],
                            SQL("AND s.list_id IN %s", tuple(f['list_ids'])) if f['list_ids'] else SQL("")))[0]['n']
        blacklisted = self._q(SQL("SELECT count(*) AS n FROM mail_blacklist WHERE active"))[0]['n']
        open_tracked = bool(row['opened']) or bool(self._q(SQL(
            "SELECT 1 AS x FROM mailing_trace WHERE open_datetime IS NOT NULL LIMIT 1")))
        kpis = dict(row, unsubscribed=unsub, blacklisted=blacklisted,
                    delivery_rate=_rate(row['delivered'], row['sent']),
                    open_rate=_rate(row['opened'], row['delivered']),
                    click_rate=_rate(row['clicked'], row['delivered']),
                    bounce_rate=_rate(row['bounced'], row['sent']),
                    unsubscribe_rate=_rate(unsub, row['delivered']),
                    open_tracking=open_tracked)
        # ---- campaigns by status (campaign filters, created any time)
        status = {r['state']: r['n'] for r in self._q(SQL(
            "SELECT m.state, count(*) AS n FROM mailing_mailing m WHERE %s GROUP BY m.state",
            self._nc_mailing_where(f)))}
        kpis.update(campaigns=sum(status.values()), draft=status.get('draft', 0),
                    in_queue=status.get('in_queue', 0), sending=status.get('sending', 0), done=status.get('done', 0))
        # ---- companies contacted
        company_expr = SQL("COALESCE(NULLIF(p.commercial_company_name, ''), NULLIF(c.company_name, ''))")
        contact_from = SQL("""mailing_trace t JOIN mailing_mailing m ON m.id = t.mass_mailing_id
            LEFT JOIN mailing_contact c ON t.model = 'mailing.contact' AND c.id = t.res_id
            LEFT JOIN res_partner p ON p.id = COALESCE(c.partner_id, CASE WHEN t.model = 'res.partner'
                                                                        THEN t.res_id END)""")
        kpis['companies'] = self._q(SQL("SELECT count(DISTINCT %s) AS n FROM %s WHERE %s AND t.trace_status IN %s",
                                        company_expr, contact_from, tw, SENT))[0]['n']
        # ---- audience
        cw = self._nc_contact_where(f)
        aud = self._q(SQL("""
            SELECT count(*) AS contacts, count(DISTINCT c.email_normalized) AS emails,
                   count(*) FILTER (WHERE c.create_date::date BETWEEN %s AND %s) AS new_contacts,
                   count(DISTINCT COALESCE(NULLIF(p.commercial_company_name, ''), NULLIF(c.company_name, '')))
                        AS companies,
                   count(*) FILTER (WHERE bl.id IS NOT NULL) AS blacklisted,
                   count(*) FILTER (WHERE EXISTS (SELECT 1 FROM mailing_subscription s
                                                  WHERE s.contact_id = c.id AND NOT s.opt_out)) AS subscribed,
                   count(*) FILTER (WHERE EXISTS (SELECT 1 FROM mailing_subscription s WHERE s.contact_id = c.id)
                                    AND NOT EXISTS (SELECT 1 FROM mailing_subscription s
                                                    WHERE s.contact_id = c.id AND NOT s.opt_out)) AS unsubscribed,
                   count(*) FILTER (WHERE c.email_normalized IS NOT NULL AND bl.id IS NULL AND EXISTS (
                        SELECT 1 FROM mailing_subscription s WHERE s.contact_id = c.id AND NOT s.opt_out)) AS eligible
              FROM mailing_contact c
              LEFT JOIN res_partner p ON p.id = c.partner_id
              LEFT JOIN mail_blacklist bl ON bl.email = c.email_normalized AND bl.active
             WHERE %s""", f['date_from'], f['date_to'], cw))[0]
        aud['lists'] = self._q(SQL("SELECT count(*) AS n FROM mailing_list WHERE active"))[0]['n']
        labels = dict(self.env['mailing.contact']._fields['nc_source']._description_selection(self.env))
        aud['sources'] = [{'key': r['k'] or 'none', 'label': labels.get(r['k']) or self.env._("Not recorded"),
                           'n': r['n']} for r in self._q(SQL(
                               "SELECT c.nc_source AS k, count(*) AS n FROM mailing_contact c WHERE %s "
                               "GROUP BY 1 ORDER BY 2 DESC", cw))]
        country_names = SQL("COALESCE(co.name->>%s, co.name->>'en_US')", self.env.lang or 'en_US')
        aud['countries'] = self._q(SQL("""
            SELECT %s AS label, count(*) AS n FROM mailing_contact c
              LEFT JOIN res_partner p ON p.id = c.partner_id
              JOIN res_country co ON co.id = COALESCE(c.country_id, p.country_id)
             WHERE %s GROUP BY 1 ORDER BY 2 DESC LIMIT 10""", country_names, cw))
        # ---- time series (bounded by the period, grouped by day / week / month)
        unit = GROUPS[f['group']]
        series = self._q(SQL("""
            SELECT to_char(date_trunc(%s, t.create_date), 'YYYY-MM-DD') AS d,
                   count(*) FILTER (WHERE t.trace_status IN %s) AS sent,
                   count(*) FILTER (WHERE t.trace_status IN %s) AS delivered,
                   count(*) FILTER (WHERE t.trace_status = 'bounce') AS bounced,
                   count(*) FILTER (WHERE t.trace_status = 'error') AS failed,
                   count(*) FILTER (WHERE t.trace_status IN %s) AS opened,
                   count(*) FILTER (WHERE t.links_click_datetime IS NOT NULL) AS clicked
              FROM mailing_trace t %s WHERE %s GROUP BY 1 ORDER BY 1""",
                             unit, SENT, DELIVERED, OPENED, contact_join, tw))
        growth = self._q(SQL("""
            SELECT to_char(date_trunc(%s, c.create_date), 'YYYY-MM-DD') AS d, count(*) AS new_contacts
              FROM mailing_contact c WHERE c.create_date::date BETWEEN %s AND %s AND %s GROUP BY 1 ORDER BY 1""",
                             unit, f['date_from'], f['date_to'], cw))
        subs = self._q(SQL("""
            SELECT to_char(date_trunc(%s, s.create_date), 'YYYY-MM-DD') AS d, count(*) AS joined
              FROM mailing_subscription s WHERE s.create_date::date BETWEEN %s AND %s %s GROUP BY 1 ORDER BY 1""",
                           unit, f['date_from'], f['date_to'],
                           SQL("AND s.list_id IN %s", tuple(f['list_ids'])) if f['list_ids'] else SQL("")))
        # ---- campaigns (performance table, bounded)
        campaigns = self._q(SQL("""
            SELECT m.id, m.subject AS name, m.state, m.schedule_date, m.sent_date,
                   (SELECT string_agg(l.name, ', ') FROM mail_mass_mailing_list_rel r
                      JOIN mailing_list l ON l.id = r.mailing_list_id WHERE r.mailing_mailing_id = m.id) AS audience,
                   count(t.id) AS recipients,
                   count(t.id) FILTER (WHERE t.trace_status IN %s) AS sent,
                   count(t.id) FILTER (WHERE t.trace_status IN %s) AS delivered,
                   count(t.id) FILTER (WHERE t.trace_status IN %s) AS opened,
                   count(t.id) FILTER (WHERE t.links_click_datetime IS NOT NULL) AS clicked,
                   count(t.id) FILTER (WHERE t.trace_status = 'bounce') AS bounced
              FROM mailing_mailing m
              LEFT JOIN mailing_trace t ON t.mass_mailing_id = m.id AND t.is_test_trace IS NOT TRUE
             WHERE %s AND (m.sent_date IS NULL OR m.sent_date::date BETWEEN %s AND %s
                           OR m.create_date::date BETWEEN %s AND %s)
             GROUP BY m.id ORDER BY COALESCE(m.sent_date, m.schedule_date, m.create_date) DESC LIMIT 50""",
                                SENT, DELIVERED, OPENED, self._nc_mailing_where(f),
                                f['date_from'], f['date_to'], f['date_from'], f['date_to']))
        for c in campaigns:
            c.update(delivery_rate=_rate(c['delivered'], c['sent']), open_rate=_rate(c['opened'], c['delivered']),
                     click_rate=_rate(c['clicked'], c['delivered']),
                     schedule_date=fields.Datetime.to_string(c['schedule_date']) if c['schedule_date'] else False,
                     sent_date=fields.Datetime.to_string(c['sent_date']) if c['sent_date'] else False)
        lists = self._q(SQL("""
            SELECT l.id, l.name,
                   (SELECT count(*) FROM mailing_subscription s WHERE s.list_id = l.id AND NOT s.opt_out) AS members,
                   count(t.id) FILTER (WHERE t.trace_status IN %s) AS sent,
                   count(t.id) FILTER (WHERE t.trace_status IN %s) AS delivered,
                   count(t.id) FILTER (WHERE t.trace_status IN %s) AS opened,
                   count(t.id) FILTER (WHERE t.links_click_datetime IS NOT NULL) AS clicked
              FROM mailing_list l
              LEFT JOIN mail_mass_mailing_list_rel r ON r.mailing_list_id = l.id
              LEFT JOIN mailing_mailing m ON m.id = r.mailing_mailing_id
              LEFT JOIN mailing_trace t ON t.mass_mailing_id = m.id AND t.is_test_trace IS NOT TRUE
                                       AND t.create_date::date BETWEEN %s AND %s
             WHERE l.active %s GROUP BY l.id ORDER BY 4 DESC, l.name LIMIT 20""",
                            SENT, DELIVERED, OPENED, f['date_from'], f['date_to'],
                            SQL("AND l.id IN %s", tuple(f['list_ids'])) if f['list_ids'] else SQL("")))
        for lst in lists:
            lst.update(open_rate=_rate(lst['opened'], lst['delivered']),
                       click_rate=_rate(lst['clicked'], lst['delivered']))
        # ---- contacted people and companies (sent only)
        name_expr = SQL("COALESCE(NULLIF(c.name, ''), NULLIF(p.name, ''), t.email)")
        recent_people = self._q(SQL("""
            SELECT t.email, max(%s) AS name, max(%s) AS company, max(t.sent_datetime) AS last
              FROM %s WHERE %s AND t.trace_status IN %s AND t.email IS NOT NULL
             GROUP BY t.email ORDER BY 4 DESC NULLS LAST LIMIT %s""", name_expr, company_expr, contact_from, tw,
                                    SENT, TOP))
        recent_companies = self._q(SQL("""
            SELECT %s AS company, count(DISTINCT t.email) AS people, max(t.sent_datetime) AS last
              FROM %s WHERE %s AND t.trace_status IN %s GROUP BY 1 HAVING %s IS NOT NULL
             ORDER BY 3 DESC NULLS LAST LIMIT %s""", company_expr, contact_from, tw, SENT, company_expr, TOP))
        engaged_people = self._q(SQL("""
            SELECT t.email, max(%s) AS name, max(%s) AS company,
                   count(*) FILTER (WHERE t.trace_status IN %s) AS opens,
                   count(*) FILTER (WHERE t.links_click_datetime IS NOT NULL) AS clicks
              FROM %s WHERE %s AND t.trace_status IN %s AND t.email IS NOT NULL
             GROUP BY t.email
            HAVING count(*) FILTER (WHERE t.trace_status IN %s OR t.links_click_datetime IS NOT NULL) > 0
             ORDER BY 5 DESC, 4 DESC LIMIT %s""",
                                     name_expr, company_expr, OPENED, contact_from, tw, SENT, OPENED, TOP))
        engaged_companies = self._q(SQL("""
            SELECT %s AS company, count(DISTINCT t.email) AS people,
                   count(*) FILTER (WHERE t.trace_status IN %s) AS opens,
                   count(*) FILTER (WHERE t.links_click_datetime IS NOT NULL) AS clicks
              FROM %s WHERE %s AND t.trace_status IN %s GROUP BY 1 HAVING %s IS NOT NULL
                AND count(*) FILTER (WHERE t.trace_status IN %s OR t.links_click_datetime IS NOT NULL) > 0
             ORDER BY 4 DESC, 3 DESC LIMIT %s""", company_expr, OPENED, contact_from, tw, SENT, company_expr, OPENED,
                                        TOP))
        for r in recent_people + recent_companies:
            r['last'] = fields.Datetime.to_string(r['last']) if r.get('last') else False
        people = SQL("SELECT count(DISTINCT t.email) AS n FROM mailing_trace t %s WHERE %s AND ", contact_join, tw)
        engagement = dict(
            opened_people=self._q(SQL("%s t.trace_status IN %s", people, OPENED))[0]['n'],
            clicked_people=self._q(SQL("%s t.links_click_datetime IS NOT NULL", people))[0]['n'],
            replied_people=self._q(SQL("%s t.trace_status = 'reply'", people))[0]['n'])
        # ---- recent activity (recorded events only)
        activity = self._nc_activity(f)
        return {
            'filters': {k: (fields.Date.to_string(v) if k in ('date_from', 'date_to') else v) for k, v in f.items()},
            'kpis': kpis, 'audience': aud, 'engagement': engagement, 'series': series, 'growth': growth,
            'subscriptions': subs, 'campaigns': campaigns, 'lists': lists, 'recent_people': recent_people,
            'recent_companies': recent_companies, 'engaged_people': engaged_people,
            'engaged_companies': engaged_companies, 'activity': activity,
        }

    @api.model
    def _nc_activity(self, f):
        rows = self._q(SQL("""
            (SELECT 'created' AS kind, m.id AS res_id, m.subject AS label, m.create_date AS at
               FROM mailing_mailing m WHERE %s AND m.create_date::date BETWEEN %s AND %s)
            UNION ALL
            (SELECT 'scheduled', m.id, m.subject, m.schedule_date FROM mailing_mailing m
              WHERE %s AND m.schedule_date IS NOT NULL AND m.schedule_date::date BETWEEN %s AND %s)
            UNION ALL
            (SELECT 'sent', m.id, m.subject, m.sent_date FROM mailing_mailing m
              WHERE %s AND m.sent_date IS NOT NULL AND m.sent_date::date BETWEEN %s AND %s)
            UNION ALL
            (SELECT 'unsubscribed', s.contact_id, c.email, s.opt_out_datetime FROM mailing_subscription s
               JOIN mailing_contact c ON c.id = s.contact_id
              WHERE s.opt_out AND s.opt_out_datetime::date BETWEEN %s AND %s)
            UNION ALL
            (SELECT 'imported', c.id, c.email, c.create_date FROM mailing_contact c
              WHERE c.nc_source IN ('import', 'contacts') AND c.create_date::date BETWEEN %s AND %s)
            UNION ALL
            (SELECT CASE WHEN t.trace_status = 'bounce' THEN 'bounced' ELSE 'failed' END, t.mass_mailing_id, t.email,
                    t.write_date FROM mailing_trace t
              WHERE t.trace_status IN ('bounce', 'error') AND t.is_test_trace IS NOT TRUE
                AND t.write_date::date BETWEEN %s AND %s)
            ORDER BY 4 DESC NULLS LAST LIMIT 15""",
                           self._nc_mailing_where(f), f['date_from'], f['date_to'],
                           self._nc_mailing_where(f), f['date_from'], f['date_to'],
                           self._nc_mailing_where(f), f['date_from'], f['date_to'],
                           f['date_from'], f['date_to'], f['date_from'], f['date_to'],
                           f['date_from'], f['date_to']))
        for r in rows:
            r['at'] = fields.Datetime.to_string(r['at']) if r['at'] else False
        return rows

    @api.model
    def nc_dashboard_options(self):
        self._nc_check()
        return {
            'mailings': self.env['mailing.mailing'].search_read(
                [('mailing_type', '=', 'mail')], ['subject'], order='id desc', limit=200),
            'lists': self.env['mailing.list'].search_read([], ['name'], order='name', limit=200),
            'users': [{'id': u.id, 'name': u.name} for u in self.env['mailing.mailing'].search(
                [('mailing_type', '=', 'mail')], limit=500).user_id],
            'tags': self.env['res.partner.category'].search_read([], ['name'], order='name', limit=200),
        }
