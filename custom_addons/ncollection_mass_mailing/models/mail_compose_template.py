# -*- coding: utf-8 -*-
"""Directive five, R06: the campaign templates in the INDIVIDUAL e-mail composer.

Odoo 19 Community keeps two template kinds, and they are not merged here (they behave differently):
  * campaign templates = Odoo's own FAVOURITE MAILINGS (``mailing.mailing.favorite``): what the campaign editor offers;
  * message templates = ``mail.template`` (transactional, per model), what the composer's own selector lists.
The composer's selector only knows the second kind, so a contact's "Send Email" showed none of the campaign templates.
This adds a picker over the SAME favourite mailings (no copy, no third library): choosing one fills the subject and
the body, rendered for the recipient with Odoo's own renderer (placeholders resolved, formatting kept); everything
stays editable before Send. Read as the user: mailing access rules decide which templates are listed."""
from odoo import api, fields, models

CONTACT_MODELS = ('mailing.contact', 'res.partner')


class MailComposeMessage(models.TransientModel):
    _inherit = 'mail.compose.message'

    nc_mailing_template_id = fields.Many2one(
        'mailing.mailing', string='Campaign template',
        domain="[('favorite', '=', True), ('mailing_type', '=', 'mail')]",
        help="A template saved in Email Marketing (Manage Templates). Its subject and body are filled in for this "
             "recipient and can be edited before sending.")

    def _nc_template_target(self, template):
        """(model, res_id) to render the template for: the composer's own record when the template is built on that
        model, else the linked contact of a mailing contact (and vice versa); None when there is nothing to render."""
        self.ensure_one()
        res_ids = self._evaluate_res_ids() if hasattr(self, '_evaluate_res_ids') else []
        if not res_ids or not self.model:
            return None
        model, res_id = self.model, res_ids[0]
        want = template.mailing_model_real
        if want == model:
            return model, res_id
        record = self.env[model].browse(res_id)
        if want == 'res.partner' and model == 'mailing.contact' and record.partner_id:
            return 'res.partner', record.partner_id.id
        if want == 'mailing.contact' and model == 'res.partner':
            contact = self.env['mailing.contact'].search([('partner_id', '=', res_id)], limit=1)
            if contact:
                return 'mailing.contact', contact.id
        return None

    @api.onchange('nc_mailing_template_id')
    def _onchange_nc_mailing_template_id(self):
        template = self.nc_mailing_template_id
        if not template:
            return
        target = self._nc_template_target(template)
        if target:
            model, res_id = target
            renderer = template.with_context(lang=self.env.lang)
            subject = renderer._render_field('subject', [res_id], compute_lang=False).get(res_id)
            body = renderer._render_field('body_html', [res_id], compute_lang=False, engine='qweb',
                                          options={'post_process': True}).get(res_id)
        else:   # no record of the template's kind: the template as written (placeholders left visible)
            subject, body = template.subject, template.body_html
        self.subject = subject or self.subject
        self.body = body or self.body
