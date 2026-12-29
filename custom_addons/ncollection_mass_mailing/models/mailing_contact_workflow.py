# -*- coding: utf-8 -*-
"""Requirements 04 / 05 / 09 / 10 (after cc4d89f0): a mailing contact is a real communication record.

* R10 Activity: ``mailing.contact`` gets Odoo's own ``mail.activity.mixin``, so its chatter has the native Activity
  button (To-Do, Email, Call, Meeting... whatever types the workspace has), the same as a Contact.
* R04 Send Email: ``action_nc_send_email`` opens Odoo's own composer on THIS record (comment mode), recipient = the
  contact. Recipients of Odoo's composer are Contacts: the linked one; else the existing Contact with exactly this
  address; only when none exists one is created AND linked (never a duplicate, never a different address). Nothing
  is sent until the user presses Send. A blacklisted address cannot be written to.
* R05 Social profiles: the Contact is the single source of truth. A linked mailing contact shows and edits the
  Contact's own LinkedIn / Facebook / Instagram / X / TikTok (same validation, safe links); an unlinked one shows a
  hint to link it, nothing is stored twice.
* R09 Last Activity: stored, indexed, searchable, sortable fields updated from the contact's real history (an e-mail
  sent or received, a message, a logged note, a completed activity), creation when nothing else happened. Future
  scheduled activities are NOT activity that happened: they stay in Odoo's own "Next activity" fields.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize, html2plaintext

LAST_ACTIVITY_TYPES = [
    ('email_out', 'E-mail sent'),
    ('email_in', 'E-mail received'),
    ('message', 'Message'),
    ('note', 'Note'),
    ('activity', 'Activity done'),
    ('created', 'Created'),
    # directive five, R09: campaign events (mailing_trace_activity.py)
    ('campaign_sent', 'Campaign e-mail sent'),
    ('campaign_opened', 'Campaign e-mail opened'),
    ('campaign_clicked', 'Campaign link clicked'),
    ('campaign_replied', 'Campaign reply received'),
    ('campaign_bounced', 'Campaign e-mail bounced'),
    ('campaign_failed', 'Campaign e-mail failed'),
]


class MailingContactWorkflow(models.Model):
    _name = 'mailing.contact'
    _inherit = ['mailing.contact', 'mail.activity.mixin']

    # ---- R05: the Contact's social profiles, editable here when the contact is linked
    nc_linkedin = fields.Char(related='partner_id.nc_linkedin', readonly=False, related_sudo=False)
    nc_facebook = fields.Char(related='partner_id.nc_facebook', readonly=False, related_sudo=False)
    nc_instagram = fields.Char(related='partner_id.nc_instagram', readonly=False, related_sudo=False)
    nc_x = fields.Char(related='partner_id.nc_x', readonly=False, related_sudo=False)
    nc_tiktok = fields.Char(related='partner_id.nc_tiktok', string='TikTok', readonly=False, related_sudo=False)
    nc_linkedin_url = fields.Char(related='partner_id.nc_linkedin_url', string='LinkedIn Link', related_sudo=False)
    nc_facebook_url = fields.Char(related='partner_id.nc_facebook_url', string='Facebook Link', related_sudo=False)
    nc_instagram_url = fields.Char(related='partner_id.nc_instagram_url', string='Instagram Link', related_sudo=False)
    nc_x_url = fields.Char(related='partner_id.nc_x_url', string='X (Twitter) Link', related_sudo=False)
    nc_tiktok_url = fields.Char(related='partner_id.nc_tiktok_url', string='TikTok Link', related_sudo=False)

    # ---- R09: the last thing that HAPPENED with this contact (stored: server-side search, sort and filters)
    nc_last_activity_date = fields.Datetime(string='Last Activity Date', index=True, readonly=True, copy=False)
    nc_last_activity_type = fields.Selection(LAST_ACTIVITY_TYPES, string='Last Activity Type', index=True,
                                             readonly=True, copy=False)
    nc_last_activity_summary = fields.Char(string='Last Activity Summary', readonly=True, copy=False)
    nc_last_activity_display = fields.Char(string='Last Activity', compute='_compute_nc_last_activity_display')
    nc_last_message_id = fields.Many2one('mail.message', string='Last Activity Message', readonly=True,
                                         copy=False, ondelete='set null', index='btree_not_null')

    # ------------------------------------------------------------------ R04
    def action_nc_send_email(self):
        self.ensure_one()
        self.check_access('write')
        email = email_normalize(self.email)
        if not email:
            raise UserError(self.env._("This contact has no valid e-mail address."))
        if self.is_blacklisted:
            raise UserError(self.env._(
                "%s is blacklisted (the person asked to receive no e-mail). Remove it from the blacklist first.",
                email))
        partner = self._nc_recipient_partner(email)
        # REQ-003 / REQ-004: the ONE individual composer and layout (models/individual_email.py)
        return self._nc_individual_composer_action(self, partner)

    def _nc_recipient_partner(self, email):
        """The Contact the composer addresses: linked > existing with exactly this address > a new one.

        REQ-003: an existing Contact found only by its e-mail is ADDRESSED but never linked (two Contacts may share an
        address; linking is an explicit choice in the form). Only a Contact created here for this mailing contact is
        linked to it."""
        self.ensure_one()
        if self.partner_id and email_normalize(self.partner_id.email) == email:
            return self.partner_id
        Partner = self.env['res.partner']
        partner = Partner.search([('email_normalized', '=', email)], limit=1)
        if not partner:
            partner = Partner.create({'name': self.name or email, 'email': email})
            if not self.partner_id:
                self.partner_id = partner
        return partner

    # ------------------------------------------------------------------ R09
    # ONE source: the history the user reads in the contact's form: the messages of the mailing contact and of its
    # Contact (mailing_contact_unified.py; not those of a Contact kept to one company, as this list is not). The
    # latest meaningful one wins: newest ``date``, then highest id (a deterministic tie-break). Recomputed - never
    # "moved forward" - whenever a message of the contact is created, posted (recipients are linked AFTER the message
    # row exists, which is why an e-mail used to count as a plain message), edited or deleted. Future scheduled
    # activities are not messages; a completed one is.
    _NC_MEANINGFUL = ('email', 'comment', 'email_outgoing')

    @api.model
    def _nc_activity_kind(self, message):
        if message.nc_trace_event:
            return 'campaign_%s' % message.nc_trace_event
        if message.mail_activity_type_id:
            return 'activity'
        if message.message_type == 'email':
            return 'email_in'
        if message.message_type == 'email_outgoing':
            return 'email_out'          # REQ-05: an outgoing e-mail logged on the contact (subtype note) is an e-mail
        if message.message_type in ('comment', 'email_outgoing'):
            note = self.env.ref('mail.mt_note', raise_if_not_found=False)
            if note and message.subtype_id == note:
                return 'note'
            if message.message_type == 'email_outgoing' or message.partner_ids or message.sudo().notification_ids \
                    .filtered(lambda n: n.notification_type == 'email'):
                return 'email_out'
            return 'message'
        return False

    @api.model
    def _nc_message_summary(self, message, contact):
        """What happened, in the message's own words: its text; the subject only when it is not just the record's
        name (the composer pre-fills the subject with it); the activity type for a completed activity."""
        text = ' '.join(html2plaintext(message.body or '').split())
        subject = (message.subject or '').strip()
        if subject and subject in (contact.name, contact.display_name, message.record_name):
            subject = ''
        if message.nc_trace_event:
            return (subject or text)[:200]
        if message.mail_activity_type_id:
            parts = [message.mail_activity_type_id.name, text]
            return ' — '.join(p for p in parts if p)[:200]
        if message.message_type == 'email' and subject:
            return subject[:200]                      # a received e-mail is known by its subject
        return (text or subject)[:200]

    def _nc_recompute_last_activity(self):
        """Set each contact's Last Activity from its chatter (idempotent: unchanged values are not written)."""
        contacts = self.sudo().exists()
        if not contacts:
            return 0
        self.env['mail.message'].flush_model()
        contacts.flush_recordset()
        self.env.cr.execute("""
            WITH thread AS (
                SELECT id, 'mailing.contact' AS model, id AS res_id FROM mailing_contact WHERE id = ANY(%(ids)s)
                UNION ALL
                SELECT c.id, 'res.partner', p.id FROM mailing_contact c JOIN res_partner p ON p.id = c.partner_id
                 WHERE c.id = ANY(%(ids)s)
                   AND (p.company_id IS NULL OR (SELECT count(*) FROM res_company) = 1))
            SELECT DISTINCT ON (t.id) t.id, m.id FROM thread t
              JOIN mail_message m ON m.model = t.model AND m.res_id = t.res_id
             WHERE m.message_type = ANY(%(types)s) OR m.mail_activity_type_id IS NOT NULL
                OR m.nc_trace_id IS NOT NULL
          ORDER BY t.id, m.date DESC, m.id DESC""", {'ids': contacts.ids, 'types': list(self._NC_MEANINGFUL)})
        latest = dict(self.env.cr.fetchall())
        # one recordset: the winners share one prefetch (no query per contact)
        Message = self.env['mail.message'].sudo().browse(list(set(latest.values())))
        by_id = {message.id: message for message in Message}
        winners = {contact_id: by_id[message_id] for contact_id, message_id in latest.items()}
        changed = 0
        for contact in contacts:
            message = winners.get(contact.id, Message.browse())
            kind = message and self._nc_activity_kind(message)
            if message and kind:
                vals = {'nc_last_activity_date': message.date, 'nc_last_activity_type': kind,
                        'nc_last_activity_summary': self._nc_message_summary(message, contact) or False,
                        'nc_last_message_id': message.id}
            else:
                vals = {'nc_last_activity_date': contact.create_date, 'nc_last_activity_type': 'created',
                        'nc_last_activity_summary': False, 'nc_last_message_id': False}
            current = {'nc_last_activity_date': contact.nc_last_activity_date,
                       'nc_last_activity_type': contact.nc_last_activity_type,
                       'nc_last_activity_summary': contact.nc_last_activity_summary or False,
                       'nc_last_message_id': contact.nc_last_message_id.id or False}
            if current != vals:
                contact.with_context(tracking_disable=True).write(vals)
                changed += 1
        return changed

    @api.depends('nc_last_activity_type', 'nc_last_activity_summary')
    @api.depends_context('lang')
    def _compute_nc_last_activity_display(self):
        labels = dict(self._fields['nc_last_activity_type']._description_selection(self.env))
        for contact in self:
            kind = contact.nc_last_activity_type
            label = labels.get(kind) if kind else ''
            summary = contact.nc_last_activity_summary
            contact.nc_last_activity_display = ('%s: %s' % (label, summary)) if label and summary else (label or '')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._nc_recompute_last_activity()
        return records

    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        self._nc_recompute_last_activity()               # the recipients / notifications now exist
        return message

    def action_nc_open_last_activity(self):
        """Open the contact with its chatter scrolled to, and highlighting, the exact Last Activity message."""
        self.ensure_one()
        partner = self.partner_id
        url = '/odoo/res.partner/%d' % partner.id if partner and partner.has_access('read') \
            else '/odoo/mailing.contact/%d' % self.id
        if self.nc_last_message_id:
            url += '?highlight_message_id=%d' % self.nc_last_message_id.id
        return {'type': 'ir.actions.act_url', 'url': url, 'target': 'self'}


class MailMessageLastActivity(models.Model):
    _inherit = 'mail.message'

    @api.model
    def _nc_contacts_of(self, messages):
        ids, partner_ids = set(), set()
        for m in messages.sudo():
            if m.res_id and m.model in ('mailing.contact', 'res.partner'):
                (ids if m.model == 'mailing.contact' else partner_ids).add(m.res_id)
        contacts = self.env['mailing.contact'].sudo().browse(sorted(ids))
        if partner_ids:
            contacts |= contacts.search([('partner_id', 'in', sorted(partner_ids))])
        return contacts

    @api.model_create_multi
    def create(self, vals_list):
        messages = super().create(vals_list)
        if self.env.context.get('nc_skip_last_activity'):   # the caller recomputes once for the whole batch
            return messages
        if any(vals.get('model') in ('mailing.contact', 'res.partner') for vals in vals_list):
            self._nc_contacts_of(messages)._nc_recompute_last_activity()
        return messages

    def write(self, vals):
        contacts = self._nc_contacts_of(self)
        result = super().write(vals)
        if contacts and {'date', 'body', 'subject', 'message_type', 'subtype_id', 'model', 'res_id',
                         'mail_activity_type_id'} & set(vals):
            (contacts | self._nc_contacts_of(self))._nc_recompute_last_activity()
        return result

    def unlink(self):
        contacts = self._nc_contacts_of(self)
        result = super().unlink()
        contacts._nc_recompute_last_activity()
        return result
