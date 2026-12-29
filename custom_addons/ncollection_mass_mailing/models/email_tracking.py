# -*- coding: utf-8 -*-
"""Mailing List Contacts: "Email Status", the state of the LAST e-mail sent to each contact.

What is known, and from where
  * A campaign e-mail has Odoo's own ``mailing.trace`` (sent, opened, replied, bounced).
  * An individual e-mail (Send Email on a contact, the mail workspace composer) had no tracking at all. It now gets one
    row per recipient (``nc.email.track``) and its own tracking picture.
The two meet in ONE query (``_nc_last_emails``): the newest e-mail that really left, campaign or individual.

The states: read / unread / replied / not delivered (bounced or refused) / e-mail sent. "E-mail sent" is the honest
answer when an opening CANNOT be known: an e-mail sent before this tracking existed, or one copy shared by several
addresses (To + Cc), where a loaded picture does not say who loaded it. A contact never written to has no state.

An opening is a loaded picture, not a proof of reading: a program that blocks pictures never reports one, and a privacy
proxy may report one by itself. A reply always counts as read. A load by a signed-in user of this workspace (someone
looking at their own Sent copy) is not an opening.
"""
import logging

from odoo import api, fields, models, tools
from odoo.tools import SQL, email_normalize, email_split

_logger = logging.getLogger(__name__)

INDIVIDUAL_MODELS = ('res.partner', 'mailing.contact')
EMAIL_STATES = [('read', 'Read'), ('unread', 'Unread'), ('replied', 'Replied'), ('sent', 'E-mail sent'),
                ('failed', 'Not delivered')]


class NcEmailTrack(models.Model):
    _name = 'nc.email.track'
    _description = 'Individual e-mail: opened / replied, per recipient'
    _order = 'id desc'
    _rec_name = 'email'

    email = fields.Char('Recipient', required=True, index=True, readonly=True)
    message_id = fields.Char('Message-ID', index='btree_not_null', readonly=True)
    mail_mail_id_int = fields.Integer('Mail ID (tech)', index='btree_not_null', readonly=True)
    sent_datetime = fields.Datetime('Sent On', required=True, readonly=True)
    tracked = fields.Boolean('Opening can be known', readonly=True)
    open_datetime = fields.Datetime('Opened On', readonly=True)
    reply_datetime = fields.Datetime('Replied On', readonly=True)
    failed = fields.Boolean('Not delivered', readonly=True)

    # ------------------------------------------------------------------ the tracking picture
    @api.model
    def _nc_token(self, track_id):
        return tools.hmac(self.env(su=True), 'nc-email-track-open', track_id)

    def _nc_open_url(self, base_url):
        self.ensure_one()
        return tools.urls.urljoin(base_url, 'mail/track/nc/%d/%s/blank.gif' % (self.id, self._nc_token(self.id)))

    def _nc_set_opened(self):
        self.filtered(lambda r: not r.open_datetime).write({'open_datetime': fields.Datetime.now()})

    # ------------------------------------------------------------------ evidence from received e-mails
    @api.model
    def _nc_find(self, message_ids, address):
        """The rows of these Message-IDs for this address. One e-mail to one person needs no address: people do
        answer from another address of theirs."""
        ids = [i for i in message_ids or [] if i]
        if not ids:
            return self.browse()
        rows = self.sudo().search([('message_id', 'in', ids)])
        mine = rows.filtered(lambda r: r.email == email_normalize(address or ''))
        return mine or (rows if len(rows) == 1 else self.browse())

    @api.model
    def _nc_mark_replied(self, message_ids, sender, date=None):
        date = date or fields.Datetime.now()
        rows = self._nc_find(message_ids, sender).filtered(lambda r: not r.reply_datetime)
        for row in rows:
            row.write({'reply_datetime': date, 'open_datetime': row.open_datetime or date, 'failed': False})
        return rows

    @api.model
    def _nc_mark_failed(self, message_ids, address):
        rows = self._nc_find(message_ids, address).filtered(lambda r: not r.failed and not r.reply_datetime)
        rows.write({'failed': True})
        return rows


class MailMailTrack(models.Model):
    _inherit = 'mail.mail'

    def _nc_is_individual(self):
        """Written by a person to a contact: Send Email / a message on a Contact or mailing contact, or the mail
        workspace composer. Campaigns have their traces; every other application e-mail stays untouched."""
        self.ensure_one()
        if self.mailing_id:
            return False
        if self.env.context.get('nc_workspace_send'):
            return True
        return bool(self.model in INDIVIDUAL_MODELS and self.res_id
                    and self.message_type in ('comment', 'email_outgoing'))

    def _prepare_outgoing_list(self, mail_server=False, doc_to_followers=None):
        email_list = super()._prepare_outgoing_list(mail_server=mail_server, doc_to_followers=doc_to_followers)
        if self._nc_is_individual():
            try:
                with self.env.cr.savepoint():
                    self._nc_track_outgoing(email_list)
            except Exception:  # noqa: BLE001 - tracking must never stop an e-mail
                _logger.warning('e-mail %s leaves without opening tracking', self.id, exc_info=True)
        return email_list

    def _nc_track_outgoing(self, email_list):
        Track = self.env['nc.email.track'].sudo()
        known = {row.email: row for row in Track.search([('mail_mail_id_int', '=', self.id)])}
        now = fields.Datetime.now()
        pictures = []
        for values in email_list:
            addresses = list(dict.fromkeys(a for a in values.get('email_to_normalized') or [] if a))
            tracked = len(addresses) == 1 and not tools.is_html_empty(values['body'])
            for address in addresses:
                vals = {'message_id': self.message_id or False, 'sent_datetime': now, 'tracked': tracked,
                        'failed': False}
                if address in known:                  # Odoo tries the same mail again: the same row
                    known[address].write(vals)
                else:
                    known[address] = Track.create(dict(vals, email=address, mail_mail_id_int=self.id))
            if tracked:
                pictures.append((values, known[addresses[0]]))
        base_url = self.get_base_url()
        for values, row in pictures:
            values['body'] = tools.mail.append_content_to_html(
                values['body'], '<img src="%s" alt="" width="1" height="1"/>' % row._nc_open_url(base_url),
                plaintext=False)

    def _postprocess_sent_message(self, success_pids, success_emails, failure_reason=False, failure_type=None):
        if failure_type:
            reached = {email_normalize(a) for text in success_emails or [] for a in email_split(text or '')}
            reached |= {email_normalize(p.email or '') for p in success_pids or [] if p}
            rows = self.env['nc.email.track'].sudo().search([('mail_mail_id_int', 'in', self.ids)])
            rows.filtered(lambda r: r.email not in reached).write({'failed': True})
        return super()._postprocess_sent_message(success_pids, success_emails, failure_reason=failure_reason,
                                                 failure_type=failure_type)


class MailThreadTrack(models.AbstractModel):
    _inherit = 'mail.thread'

    @api.model
    def _message_route_process(self, message, message_dict, routes):
        # the same point where Odoo marks a campaign as replied; an automatic answer is not a reply
        if routes and (message.get('Auto-Submitted') or 'no').strip().lower() == 'no':
            references = tools.mail.mail_header_msgid_re.findall(
                message_dict.get('references') or message_dict.get('in_reply_to') or '')
            self.env['nc.email.track']._nc_mark_replied(references, message_dict.get('email_from'))
        return super()._message_route_process(message, message_dict, routes)

    @api.model
    def _routing_handle_bounce(self, email_message, message_dict):
        super()._routing_handle_bounce(email_message, message_dict)
        self.env['nc.email.track']._nc_mark_failed(message_dict.get('bounced_msg_ids'),
                                                   message_dict.get('bounced_email'))


class MailingTraceStatus(models.Model):
    _inherit = 'mailing.trace'

    email = fields.Char(index=True)
    message_id = fields.Char(index='btree_not_null')

    _nc_document_idx = models.Index('(model, res_id)')

    @api.model
    def _nc_mark_replied(self, message_ids, sender, date=None):
        """A reply that arrived through the mail workspace instead of Odoo's own gateway: Odoo's own steps, only for
        the recipient who really answered."""
        ids, address = [i for i in message_ids or [] if i], email_normalize(sender or '')
        if not ids or not address:
            return self.browse()
        traces = self.sudo().search([('message_id', 'in', ids), ('email', '=', address),
                                     ('is_test_trace', '=', False), ('trace_status', '!=', 'reply')])
        if traces:
            traces.set_opened()
            traces.set_replied()
            if date:
                traces.write({'reply_datetime': date})
        return traces


class MailingContactEmailState(models.Model):
    _inherit = 'mailing.contact'

    nc_email_state = fields.Selection(
        EMAIL_STATES, string='Email Status', compute='_compute_nc_email_state', search='_search_nc_email_state',
        help='The last e-mail sent to this contact, campaign or individual. Empty: no e-mail was ever sent. "Read" '
             'means its picture was loaded; "E-mail sent" means its opening cannot be known.')
    nc_email_sent_on = fields.Datetime('Last E-mail On', compute='_compute_nc_email_state')
    nc_email_opened_on = fields.Datetime('E-mail Opened On', compute='_compute_nc_email_state')

    @api.model
    def _nc_last_emails(self, contact_ids=None):
        """[(contact id, state, sent on, opened on)] of each contact's newest sent e-mail."""
        self.flush_model(['email', 'email_normalized'])
        self.env['mailing.trace'].flush_model()
        self.env['nc.email.track'].flush_model()
        scope = SQL('TRUE') if contact_ids is None else SQL('id = ANY(%s)', list(contact_ids))
        trace = SQL("""t.id, coalesce(t.sent_datetime, t.create_date) AS sent_on,
                       CASE WHEN t.trace_status = 'reply' THEN 'replied'
                            WHEN t.trace_status IN ('bounce', 'error') THEN 'failed'
                            WHEN t.open_datetime IS NOT NULL OR t.trace_status = 'open' THEN 'read'
                            ELSE 'unread' END AS state,
                       t.open_datetime AS opened_on""")
        left = SQL("""t.trace_status IN ('pending', 'sent', 'open', 'reply', 'bounce', 'error')
                      AND t.trace_type = 'mail' AND NOT coalesce(t.is_test_trace, FALSE)""")
        self.env.cr.execute(SQL("""
            WITH contact AS (SELECT id, email_normalized AS email FROM mailing_contact WHERE %(scope)s),
            sent AS (
                SELECT c.id AS contact_id, %(trace)s FROM contact c
                  JOIN mailing_trace t ON t.model = 'mailing.contact' AND t.res_id = c.id WHERE %(left)s
                UNION ALL
                SELECT c.id, %(trace)s FROM contact c JOIN mailing_trace t ON t.email = c.email WHERE %(left)s
                UNION ALL
                SELECT c.id, k.id, k.sent_datetime,
                       CASE WHEN k.reply_datetime IS NOT NULL THEN 'replied' WHEN k.failed THEN 'failed'
                            WHEN k.open_datetime IS NOT NULL THEN 'read' WHEN k.tracked THEN 'unread'
                            ELSE 'sent' END,
                       k.open_datetime
                  FROM contact c JOIN nc_email_track k ON k.email = c.email)
            SELECT DISTINCT ON (contact_id) contact_id, state, sent_on, opened_on
              FROM sent ORDER BY contact_id, sent_on DESC, id DESC""", scope=scope, trace=trace, left=left))
        return self.env.cr.fetchall()

    @api.depends('email_normalized')
    def _compute_nc_email_state(self):
        last = {row[0]: row[1:] for row in self._nc_last_emails(self._origin.ids)} if self._origin.ids else {}
        for contact in self:
            state, sent_on, opened_on = last.get(contact._origin.id) or (False, False, False)
            contact.nc_email_state = state
            contact.nc_email_sent_on = sent_on
            contact.nc_email_opened_on = opened_on

    @api.model
    def _search_nc_email_state(self, operator, value):
        if operator not in ('in', 'not in'):
            return NotImplemented
        wanted = set(value)
        rows = self._nc_last_emails()
        ids = [row[0] for row in rows if row[1] in wanted]
        if False not in wanted:
            return [('id', operator, ids)]
        # "empty" = never written to: everyone except the contacts whose state was not asked for
        others = [row[0] for row in rows if row[1] not in wanted]
        return [('id', 'not in' if operator == 'in' else 'in', others)]
