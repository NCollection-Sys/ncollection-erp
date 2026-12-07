# -*- coding: utf-8 -*-
"""Mailing contacts linked to Contacts (res.partner).

Policy (TENANT_EMAIL_MARKETING.md):
  * A mailing contact may point to ONE contact (``partner_id``). The contact's data is READ through it, live
    (related, read with the user's own rights): never copied, so it cannot drift. Name and email stay the mailing
    contact's own (what the mailing uses): a later change of the contact's email does not silently re-target mail.
  * Linking never changes a subscription, an opt-out or the blacklist: consent is not implied by a link.
  * ``nc_source`` records how the mailing contact came in, from now on. Rows that existed before carry no source
    ("not recorded"); nothing is guessed.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.ncollection_contacts.models.res_partner import normalize_whatsapp

SOURCES = [
    ('manual', 'Added manually'),
    ('import', 'Imported from a file'),
    ('contacts', 'Linked from Contacts'),
    ('crm', 'From CRM'),
]


# every related field below uses related_sudo=False: the contact's data is read with the user's OWN rights (record
# rules, allowed companies), never elevated

class MailingContact(models.Model):
    _inherit = 'mailing.contact'

    partner_id = fields.Many2one('res.partner', string='Contact', index='btree_not_null', ondelete='set null',
                                 help="The contact (Contacts app) this mailing contact belongs to.")
    nc_marketing_refused = fields.Boolean(
        string='Refused Marketing by Inclusion', readonly=True, index=True, copy=False,
        help="Unsubscribed through a mailing that reached this email only by inclusion: no later inclusion sends to "
             "it. List subscriptions are not changed by this.")
    nc_marketing_refused_date = fields.Datetime(string='Refused On', readonly=True, copy=False)
    nc_source = fields.Selection(SOURCES, string='Source', readonly=True, index=True,
                                 help="How this mailing contact was added. Empty: added before sources were "
                                      "recorded.")
    # the linked contact's data (live, read-only, never copied)
    nc_partner_company = fields.Char(related='partner_id.commercial_company_name', string='Company (Contact)',
                                     readonly=True, related_sudo=False)
    nc_phone = fields.Char(related='partner_id.phone', string='Phone', readonly=True, related_sudo=False)
    nc_partner_whatsapp = fields.Char(related='partner_id.nc_whatsapp', string='WhatsApp (Contact)', readonly=True,
                                      related_sudo=False)
    # own WhatsApp of a mailing contact with NO linked contact. Once linked, the contact's number is the one shown and
    # used (source of truth = Contacts); the own value is kept untouched, never copied over either way.
    nc_whatsapp = fields.Char(string='WhatsApp', help="WhatsApp number of this mailing contact when it is not linked to a "
                                                     "contact. A linked contact's own WhatsApp number takes precedence.")
    nc_street = fields.Char(related='partner_id.street', string='Street', readonly=True, related_sudo=False)
    nc_street2 = fields.Char(related='partner_id.street2', string='Street 2', readonly=True, related_sudo=False)
    nc_city = fields.Char(related='partner_id.city', string='City', readonly=True, related_sudo=False)
    nc_state_id = fields.Many2one(related='partner_id.state_id', string='State', readonly=True, related_sudo=False)
    nc_zip = fields.Char(related='partner_id.zip', string='ZIP', readonly=True, related_sudo=False)
    nc_partner_country_id = fields.Many2one(related='partner_id.country_id', string='Country (Contact)',
                                            readonly=True, related_sudo=False)
    nc_website = fields.Char(related='partner_id.website', string='Website', readonly=True, related_sudo=False)
    nc_ref = fields.Char(related='partner_id.ref', string='Reference', readonly=True, related_sudo=False)
    nc_partner_tag_ids = fields.Many2many(related='partner_id.category_id', string='Tags (Contact)', readonly=True,
                                          related_sudo=False)
    nc_is_company = fields.Boolean(related='partner_id.is_company', string='Is a Company', readonly=True,
                                   related_sudo=False)
    nc_linkedin = fields.Char(related='partner_id.nc_linkedin', string='LinkedIn', readonly=True, related_sudo=False)
    nc_facebook = fields.Char(related='partner_id.nc_facebook', string='Facebook', readonly=True, related_sudo=False)
    nc_instagram = fields.Char(related='partner_id.nc_instagram', string='Instagram', readonly=True,
                               related_sudo=False)
    nc_x = fields.Char(related='partner_id.nc_x', string='X (Twitter)', readonly=True, related_sudo=False)
    nc_has_social = fields.Boolean(related='partner_id.nc_has_social', string='Has a Social Profile', readonly=True,
                                   related_sudo=False)

    @api.model
    def _nc_normalize_whatsapp(self, vals):
        if "nc_whatsapp" in vals:
            try:
                vals["nc_whatsapp"] = normalize_whatsapp(vals["nc_whatsapp"])
            except ValueError:
                raise ValidationError(self.env._(
                    "WhatsApp: enter a phone number (digits, optionally starting with + or 00). Got: %(value)s",
                    value=vals["nc_whatsapp"])) from None
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        source = self.env.context.get('nc_mailing_source')
        if not source and self.env.context.get('import_file'):
            source = 'import'                               # Odoo's own spreadsheet import of mailing contacts
        for vals in vals_list:
            if not vals.get('nc_source'):
                vals['nc_source'] = source if source in dict(SOURCES) else 'manual'
        if not self.env.su:
            for vals in vals_list:
                vals.pop('nc_marketing_refused', None)       # only the unsubscribe step records a refusal
                vals.pop('nc_marketing_refused_date', None)
        for vals in vals_list:
            self._nc_normalize_whatsapp(vals)
        return super().create(vals_list)

    def write(self, vals):
        # A refusal is the PERSON's decision, recorded by the unsubscribe step (as superuser): no marketing user can
        # clear or forge it through the client or RPC (readonly in the view is not a control, Rule 4)
        if not self.env.su and {'nc_marketing_refused', 'nc_marketing_refused_date'} & set(vals):
            raise AccessError(self.env._("A refusal of marketing email is recorded only by the person's own "
                                         "unsubscribe and cannot be changed here."))
        if not self.env.su and 'email' in vals and self.filtered('nc_marketing_refused'):
            # a new address on the same row would let the refusal be lost (the refusal is matched by email)
            raise AccessError(self.env._("This contact refused marketing email: its address cannot be changed. "
                                         "Create a new contact for a new address."))
        vals = self._nc_normalize_whatsapp(dict(vals))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _nc_unlink_except_refused(self):
        # deleting the row would delete the refusal with it, and the same email could then be included again
        if not self.env.su and self.filtered('nc_marketing_refused'):
            raise AccessError(self.env._("This contact refused marketing email: it is kept so the refusal stays "
                                         "respected. Archive it instead."))
