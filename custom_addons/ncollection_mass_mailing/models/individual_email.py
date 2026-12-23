# -*- coding: utf-8 -*-
"""REQ-003 / REQ-004: ONE individual e-mail flow, rendered with THIS tenant's own identity.

Root cause of REQ-004-02 (an individual e-mail from Fresh Origin arrived with the NCollection logo, "Your Mailing
Contact", the workspace URL and "Powered by Atlas Core"): the contact composer used Odoo's notification layout
``mail.mail_notification_light``, which
  * prints "Your <model description>" + the record name as a header (a notification frame, not a business e-mail),
  * is overridden by ``ncollection_branding.mail_notification_light_branded`` to ALWAYS show a hard-coded NCollection
    logo and the system brand in the "Powered by" line (right for platform notifications, wrong for a tenant's mail),
  * prints ``company.website``, which provisioning fills with the workspace address.

An individual e-mail now renders through ``ncollection_mass_mailing.nc_individual_email_layout``: the message, then
an optional identity block built ONLY from this company's Email Identity (Settings > Company > Edit Company, tab
Email Identity): its own logo (never a platform fallback), the contact lines it chooses, its own website, social
links, a legal footer and, only when switched on, a "Powered by" line. A campaign template may override the identity
for the e-mails written from it. Rendering happens when the e-mail is sent; the stored e-mail is never re-rendered, so
editing the identity later changes no e-mail already sent.
"""
import base64
import re

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import email_normalize
from odoo.tools.image import image_data_uri, image_process

INDIVIDUAL_LAYOUT = 'ncollection_mass_mailing.nc_individual_email_layout'
SOCIAL_FIELDS = (('nc_linkedin', 'LinkedIn'), ('nc_facebook', 'Facebook'), ('nc_instagram', 'Instagram'),
                 ('nc_x', 'X'))


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_email_show_logo = fields.Boolean('Show company logo', default=True,
                                        help='The logo of this company (Edit Company). No other logo is ever used.')
    nc_email_logo_height = fields.Integer('Logo height (px)', default=48)
    nc_email_show_contact = fields.Boolean('Show company name, phone and e-mail', default=True)
    nc_email_website = fields.Char(
        'Website shown in e-mails',
        help='Left empty, no website is printed (the workspace address is never printed by itself).')
    nc_email_show_social = fields.Boolean('Show social links', default=False,
                                          help="The company's LinkedIn / Facebook / Instagram / X profiles.")
    nc_email_accent_color = fields.Char(
        'Accent colour', help="Names and links in the identity block. Empty: the company's own document colour.")
    nc_email_footer_html = fields.Html('Legal footer', sanitize=True, sanitize_attributes=True)
    nc_email_powered_by = fields.Boolean(
        'Show "Powered by"', default=False,
        help='Adds a "Powered by <system name>" line under individual e-mails. Off by default.')

    @api.constrains('nc_email_logo_height')
    def _check_nc_email_logo_height(self):
        for company in self:
            if not 16 <= (company.nc_email_logo_height or 0) <= 200:
                raise UserError(self.env._('The e-mail logo height must be between 16 and 200 pixels.'))

    @api.constrains('nc_email_accent_color')
    def _check_nc_email_accent_color(self):
        for company in self:
            if company.nc_email_accent_color and not re.fullmatch(r'#[0-9A-Fa-f]{6}', company.nc_email_accent_color):
                raise ValidationError(self.env._("A colour is a 6-digit hex value such as #1F5F8F."))

    @api.model
    def _nc_tenant_admin_company_fields(self):
        """The Owner signs their own company's e-mails: Settings > Company > Edit Company."""
        return super()._nc_tenant_admin_company_fields() | {
            'nc_email_show_logo', 'nc_email_logo_height', 'nc_email_show_contact', 'nc_email_website',
            'nc_email_show_social', 'nc_email_accent_color', 'nc_email_footer_html', 'nc_email_powered_by'}

    @api.constrains('nc_email_website')
    def _check_nc_email_website(self):
        for company in self:
            url = (company.nc_email_website or '').strip()
            if url and not url.lower().startswith(('https://', 'http://')):
                raise UserError(self.env._('The website shown in e-mails must start with https:// or http://.'))

    def _nc_email_logo_src(self):
        """This company's own logo, embedded and scaled down (twice the printed height, for sharp screens). A link
        would print the workspace address and be blocked as a remote image; the mail server sends it as an inline
        part (ncollection_branding, mail_inline_images)."""
        self.ensure_one()
        if not self.logo or self.uses_default_logo:
            return False
        height = 2 * (self.nc_email_logo_height or 48)
        raw = image_process(base64.b64decode(self.with_context(bin_size=False).logo), size=(4 * height, height))
        return image_data_uri(base64.b64encode(raw))

    def _nc_email_identity(self, template=None):
        """The values the individual layout prints: this company's identity, narrowed or replaced by the campaign
        template's own override when it has one. Only plain values; the layout escapes them."""
        self.ensure_one()
        partner = self.partner_id
        social = []
        if self.nc_email_show_social:
            for fname, label in SOCIAL_FIELDS:
                value = partner[fname] if fname in partner._fields else False
                if value and str(value).lower().startswith(('https://', 'http://')):
                    social.append((label, value))
        identity = {
            'company_name': self.name,
            'show_logo': bool(self.nc_email_show_logo and self.logo and not self.uses_default_logo),
            'logo_url': self._nc_email_logo_src(),
            'logo_height': self.nc_email_logo_height or 48,
            'show_contact': self.nc_email_show_contact,
            'phone': self.phone or '',
            'email': self.email or '',
            'website': (self.nc_email_website or '').strip(),
            'social': social,
            'accent': self.nc_email_accent_color or self.primary_color or '#454748',
            'footer': self.nc_email_footer_html or '',
            'powered_by': self.nc_email_powered_by,
            'brand_name': self.env['ncollection.product.branding'].sudo().nc_brand()['name']
            if 'ncollection.product.branding' in self.env else '',
        }
        if template and template.nc_layout_override:
            identity.update({
                'show_logo': bool(template.nc_layout_show_logo and identity['show_logo']),
                'show_contact': template.nc_layout_show_contact,
                'website': (template.nc_layout_website or '').strip() or identity['website'],
                'footer': template.nc_layout_footer_html or identity['footer'],
                'powered_by': template.nc_layout_powered_by,
            })
        return identity


class MailingMailingLayout(models.Model):
    """A campaign template (favourite mailing) may carry its own identity for the individual e-mails written from
    it."""
    _inherit = 'mailing.mailing'

    nc_layout_override = fields.Boolean('Own e-mail identity',
                                        help="Individual e-mails written from this template use the settings below "
                                             "instead of the company's Email Identity.")
    nc_layout_show_logo = fields.Boolean('Show company logo', default=True)
    nc_layout_show_contact = fields.Boolean('Show company contact lines', default=True)
    nc_layout_website = fields.Char('Website')
    nc_layout_footer_html = fields.Html('Footer', sanitize=True, sanitize_attributes=True)
    nc_layout_powered_by = fields.Boolean('Show "Powered by"', default=False)

    @api.constrains('nc_layout_website')
    def _check_nc_layout_website(self):
        for mailing in self:
            url = (mailing.nc_layout_website or '').strip()
            if url and not url.lower().startswith(('https://', 'http://')):
                raise UserError(self.env._('The website shown in e-mails must start with https:// or http://.'))


class ResPartnerSendEmail(models.Model):
    _inherit = 'res.partner'

    def action_nc_send_email(self):
        """REQ-003: the same Send Email as a mailing contact's chatter, on a Contact."""
        self.ensure_one()
        self.check_access('read')
        email = email_normalize(self.email)
        if not email:
            raise UserError(self.env._("This contact has no valid e-mail address."))
        if self.is_blacklisted:
            raise UserError(self.env._(
                "%s is blacklisted (the person asked to receive no e-mail). Remove it from the blacklist first.",
                email))
        return self.env['mailing.contact']._nc_individual_composer_action(self, self)


class MailingContactSendEmail(models.Model):
    _inherit = 'mailing.contact'

    @api.model
    def _nc_individual_composer_action(self, record, partner):
        """The ONE individual composer (Odoo's own, comment mode) on ``record``, addressed to ``partner``."""
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Send Email"),
            'res_model': 'mail.compose.message',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {
                'default_composition_mode': 'comment',
                'default_model': record._name,
                'default_res_ids': record.ids,
                'default_partner_ids': partner.ids,
                'default_subtype_xmlid': 'mail.mt_comment',
                'default_email_layout_xmlid': INDIVIDUAL_LAYOUT,
                'nc_individual_email': True,
            },
        }


class MailComposeIndividualLayout(models.TransientModel):  # pylint: disable=no-wizard-in-models
    _inherit = 'mail.compose.message'

    def _action_send_mail(self, auto_commit=False):
        # the identity override of the chosen campaign template reaches the layout through the render context
        individual = self.filtered(lambda c: c.composition_mode == 'comment' and not c.mass_mailing_id
                                   and c.email_layout_xmlid == INDIVIDUAL_LAYOUT)
        if len(individual) == 1 and individual.nc_mailing_template_id.nc_layout_override:
            self = self.with_context(nc_layout_mailing_id=individual.nc_mailing_template_id.id)  # noqa: PLW0642
        return super()._action_send_mail(auto_commit=auto_commit)


class MailThreadIndividualLayout(models.AbstractModel):
    _inherit = 'mail.thread'

    def _notify_by_email_prepare_rendering_context(self, message, msg_vals=False, model_description=False,
                                                   force_email_company=False, force_email_lang=False,
                                                   force_record_name=False):
        render_context = super()._notify_by_email_prepare_rendering_context(
            message, msg_vals=msg_vals, model_description=model_description,
            force_email_company=force_email_company, force_email_lang=force_email_lang,
            force_record_name=force_record_name)
        company = render_context.get('company') or self.env.company
        template = self.env['mailing.mailing']
        mailing_id = self.env.context.get('nc_layout_mailing_id')
        if mailing_id:
            template = self.env['mailing.mailing'].browse(int(mailing_id)).exists()
        render_context['nc_identity'] = company.sudo()._nc_email_identity(template[:1] or None)
        return render_context
