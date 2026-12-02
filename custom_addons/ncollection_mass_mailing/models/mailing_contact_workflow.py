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
from odoo.tools import email_normalize

LAST_ACTIVITY_TYPES = [
    ('email_out', 'E-mail sent'),
    ('email_in', 'E-mail received'),
    ('message', 'Message'),
    ('note', 'Note'),
    ('activity', 'Activity done'),
    ('created', 'Created'),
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
    nc_last_activity_date = fields.Datetime(string='Last Activity', index=True, readonly=True, copy=False)
    nc_last_activity_type = fields.Selection(LAST_ACTIVITY_TYPES, string='Last Activity Type', index=True,
                                             readonly=True, copy=False)
    nc_last_activity_summary = fields.Char(string='Last Activity Summary', readonly=True, copy=False)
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
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Send Email"),
            'res_model': 'mail.compose.message',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {
                'default_composition_mode': 'comment',
                'default_model': self._name,
                'default_res_ids': self.ids,
                'default_partner_ids': partner.ids,
                'default_subtype_xmlid': 'mail.mt_comment',
                'default_email_layout_xmlid': 'mail.mail_notification_light',
                'nc_individual_email': True,
            },
        }

    def _nc_recipient_partner(self, email):
        """The Contact the composer addresses: linked > existing with exactly this address > a new one (linked)."""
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
    @api.model
    def _nc_activity_kind(self, message):
        if message.mail_activity_type_id:
            return 'activity'
        if message.message_type == 'email':
            return 'email_in' if message.incoming_email_to or not message.author_id.user_ids else 'email_out'
        if message.message_type in ('comment', 'email_outgoing'):
            note = self.env.ref('mail.mt_note', raise_if_not_found=False)
            if note and message.subtype_id == note:
                return 'note'
            return 'email_out' if message.partner_ids else 'message'
        return False

    @api.model
    def _nc_register_messages(self, messages):
        """Move each contact's Last Activity forward for these new messages (never backwards)."""
        for message in messages.filtered(lambda m: m.model == 'mailing.contact' and m.res_id).sorted('date'):
            kind = self._nc_activity_kind(message)
            if not kind:
                continue
            contact = self.sudo().browse(message.res_id).exists()
            # message dates are stored to the second, a creation date is not: creation never outranks a real event
            if not contact or (contact.nc_last_activity_date and contact.nc_last_activity_type != 'created'
                               and contact.nc_last_activity_date > message.date):
                continue
            summary = message.subject or message.mail_activity_type_id.name or (
                message.preview or '')[:120] or dict(LAST_ACTIVITY_TYPES)[kind]
            contact.with_context(tracking_disable=True).write({
                'nc_last_activity_date': message.date, 'nc_last_activity_type': kind,
                'nc_last_activity_summary': summary[:120], 'nc_last_message_id': message.id,
            })

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record in records.filtered(lambda r: not r.nc_last_activity_date):
            record.with_context(tracking_disable=True).write({
                'nc_last_activity_date': record.create_date, 'nc_last_activity_type': 'created',
                'nc_last_activity_summary': self.env._("Created")})
        return records

    def action_nc_open_last_activity(self):
        """Open the message the Last Activity column points at (the contact itself when it is its creation)."""
        self.ensure_one()
        if self.nc_last_message_id:
            return {'type': 'ir.actions.act_window', 'res_model': 'mail.message', 'res_id': self.nc_last_message_id.id,
                    'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new',
                    'name': self.nc_last_activity_summary or self.env._("Last Activity")}
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'views': [(False, 'form')]}


class MailMessageLastActivity(models.Model):
    _inherit = 'mail.message'

    @api.model_create_multi
    def create(self, vals_list):
        messages = super().create(vals_list)
        if any(vals.get('model') == 'mailing.contact' for vals in vals_list):
            self.env['mailing.contact']._nc_register_messages(messages)
        return messages
