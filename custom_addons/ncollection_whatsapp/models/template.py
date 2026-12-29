# -*- coding: utf-8 -*-
"""Message templates: what Meta approves, what a document fills in, and the exact message that results.

Limits are Meta's. An approved template's text is frozen; only who may use it, and what fills the placeholders, can
still change."""
import logging
import re
import secrets as random_secrets

from itertools import chain, count

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html_escape
from odoo.tools.safe_eval import safe_eval, time

from ..lib import text as wa_text
from ..lib.graph import GraphError
from .phone import record_country, wa_number

_logger = logging.getLogger(__name__)

LANGUAGES = [
    ('af', 'Afrikaans'), ('sq', 'Albanian'), ('ar', 'Arabic'), ('ar_EG', 'Arabic (EGY)'), ('ar_AE', 'Arabic (UAE)'),
    ('ar_LB', 'Arabic (LBN)'), ('ar_MA', 'Arabic (MAR)'), ('ar_QA', 'Arabic (QAT)'), ('az', 'Azerbaijani'),
    ('be_BY', 'Belarusian'), ('bn', 'Bengali'), ('bn_IN', 'Bengali (IND)'), ('bg', 'Bulgarian'), ('ca', 'Catalan'),
    ('zh_CN', 'Chinese (CHN)'), ('zh_HK', 'Chinese (HKG)'), ('zh_TW', 'Chinese (TAI)'), ('hr', 'Croatian'),
    ('cs', 'Czech'), ('da', 'Danish'), ('prs_AF', 'Dari'), ('nl', 'Dutch'), ('nl_BE', 'Dutch (BEL)'),
    ('en', 'English'), ('en_GB', 'English (UK)'), ('en_US', 'English (US)'), ('en_AE', 'English (UAE)'),
    ('en_AU', 'English (AUS)'), ('en_CA', 'English (CAN)'), ('en_GH', 'English (GHA)'), ('en_IE', 'English (IRL)'),
    ('en_IN', 'English (IND)'), ('en_JM', 'English (JAM)'), ('en_MY', 'English (MYS)'), ('en_NZ', 'English (NZL)'),
    ('en_QA', 'English (QAT)'), ('en_SG', 'English (SGP)'), ('en_UG', 'English (UGA)'), ('en_ZA', 'English (ZAF)'),
    ('et', 'Estonian'), ('fil', 'Filipino'), ('fi', 'Finnish'), ('fr', 'French'), ('fr_BE', 'French (BEL)'),
    ('fr_CA', 'French (CAN)'), ('fr_CH', 'French (CHE)'), ('fr_CI', 'French (CIV)'), ('fr_MA', 'French (MAR)'),
    ('ka', 'Georgian'), ('de', 'German'), ('de_AT', 'German (AUT)'), ('de_CH', 'German (CHE)'), ('el', 'Greek'),
    ('gu', 'Gujarati'), ('ha', 'Hausa'), ('he', 'Hebrew'), ('hi', 'Hindi'), ('hu', 'Hungarian'), ('id', 'Indonesian'),
    ('ga', 'Irish'), ('it', 'Italian'), ('ja', 'Japanese'), ('kn', 'Kannada'), ('kk', 'Kazakh'),
    ('rw_RW', 'Kinyarwanda'),
    ('ko', 'Korean'), ('ky_KG', 'Kyrgyz (Kyrgyzstan)'), ('lo', 'Lao'), ('lv', 'Latvian'), ('lt', 'Lithuanian'),
    ('mk', 'Macedonian'), ('ms', 'Malay'), ('ml', 'Malayalam'), ('mr', 'Marathi'), ('nb', 'Norwegian'),
    ('ps_AF', 'Pashto'), ('fa', 'Persian'), ('pl', 'Polish'), ('pt_BR', 'Portuguese (BR)'),
    ('pt_PT', 'Portuguese (POR)'),
    ('pa', 'Punjabi'), ('ro', 'Romanian'), ('ru', 'Russian'), ('sr', 'Serbian'), ('si_LK', 'Sinhala'),
    ('sk', 'Slovak'),
    ('sl', 'Slovenian'), ('es', 'Spanish'), ('es_AR', 'Spanish (ARG)'), ('es_CL', 'Spanish (CHL)'),
    ('es_CO', 'Spanish (COL)'), ('es_CR', 'Spanish (CRI)'), ('es_DO', 'Spanish (DOM)'), ('es_EC', 'Spanish (ECU)'),
    ('es_HN', 'Spanish (HND)'), ('es_MX', 'Spanish (MEX)'), ('es_PA', 'Spanish (PAN)'), ('es_PE', 'Spanish (PER)'),
    ('es_ES', 'Spanish (SPA)'), ('es_UY', 'Spanish (URY)'), ('sw', 'Swahili'), ('sv', 'Swedish'), ('ta', 'Tamil'),
    ('te', 'Telugu'), ('th', 'Thai'), ('tr', 'Turkish'), ('uk', 'Ukrainian'), ('ur', 'Urdu'), ('uz', 'Uzbek'),
    ('vi', 'Vietnamese'), ('zu', 'Zulu'),
]
STATUSES = [
    ('draft', 'Draft'), ('pending', 'Pending'), ('in_appeal', 'In Appeal'), ('approved', 'Approved'),
    ('paused', 'Paused'), ('disabled', 'Disabled'), ('rejected', 'Rejected'), ('pending_deletion', 'Pending Deletion'),
    ('deleted', 'Deleted'), ('limit_exceeded', 'Limit Exceeded'), ('archived', 'Archived'),
]
EDITABLE = ('draft', 'rejected', 'paused')
# what Meta approved; the rest (users, fields behind the placeholders, sequence) stays free
FROZEN = {'account_id', 'template_name', 'lang_code', 'category', 'variable_type', 'body', 'header_type',
          'header_text',
          'header_attachment_ids', 'footer_text', 'model_id'}
HEADER_FILES = {
    'image': (('image/jpeg', 'image/png'), 5),
    'video': (('video/mp4', 'video/3gpp'), 16),
    'document': (('application/pdf',), 100),
}
MB = 1024 * 1024


class WhatsappTemplate(models.Model):
    _name = 'ncollection.whatsapp.template'
    _description = 'WhatsApp Message Template'
    _inherit = ['mail.thread']
    _order = 'sequence, id'

    name = fields.Char(required=True, tracking=True)
    template_name = fields.Char(string='Technical Name', compute='_compute_template_name', store=True, readonly=False,
                                copy=False, help="The name Meta keeps: small letters, digits and underscores.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    ready_key = fields.Char(readonly=True, copy=False)
    account_id = fields.Many2one('ncollection.whatsapp.account', string='Account', ondelete='cascade', index=True,
                                 default=lambda self: self.env[
                                     'ncollection.whatsapp.account'].sudo()._nc_for_company())
    company_ids = fields.Many2many(related='account_id.company_ids', related_sudo=True)
    template_uid = fields.Char(string='Meta Template ID', readonly=True, copy=False, index='btree_not_null')
    model_id = fields.Many2one('ir.model', string='Applies to', ondelete='cascade', required=True,
                               default=lambda self: self.env['ir.model']._get('res.partner'),
                               domain=[('is_mail_thread', '=', True), ('transient', '=', False),
                                       ('model', 'not in', ('ncollection.whatsapp.account',
                                                            'ncollection.whatsapp.template'))])
    model = fields.Char(related='model_id.model', string='Related Document Model', store=True, precompute=True)
    use_default_to = fields.Boolean(string='Default Recipient', default=True,
                                    help="Use the customer's WhatsApp number, or the phone when there is none.")
    phone_field = fields.Char(string='Phone Field', help="Which field holds the number, for example partner_id.phone.")
    category = fields.Selection([('authentication', 'Authentication'), ('marketing', 'Marketing'),
                                 ('utility', 'Utility')], required=True, default='marketing', tracking=True,
                                help="Meta charges each kind differently and may change it on review.")
    user_ids = fields.Many2many('res.users', string='Users', domain=[('share', '=', False)],
                                help="Who may send it. Empty: everyone.")
    variable_type = fields.Selection([('number', 'Number {{1}}'), ('name', 'Name {{user_name}}')], required=True,
                                     default='number')
    lang_code = fields.Selection(LANGUAGES, string='Language', required=True,
                                 default=lambda self: self._default_lang())
    header_type = fields.Selection([('none', 'None'), ('text', 'Text'), ('image', 'Image'), ('video', 'Video'),
                                    ('document', 'Document'), ('location', 'Location')], required=True, default='none')
    header_text = fields.Char(string='Header Text', size=60)
    header_attachment_ids = fields.Many2many('ir.attachment', 'ncollection_whatsapp_template_attachment_rel',
                                             string='Static File', copy=False, bypass_search_access=True)
    report_id = fields.Many2one('ir.actions.report', string='Report',
                                domain="[('model', '=', model), ('report_type', '=', 'qweb-pdf')]",
                                help="The document's own PDF, made when the message is sent.")
    body = fields.Text(tracking=True)
    footer_text = fields.Char(string='Footer Message', size=60,
                              default=lambda self: self.env._("Write 'stop' to stop receiving messages"))
    button_ids = fields.One2many('ncollection.whatsapp.template.button', 'template_id', string='Buttons', copy=True)
    variable_ids = fields.One2many('ncollection.whatsapp.template.variable', 'template_id', string='Variables',
                                   compute='_compute_variable_ids', store=True, readonly=False, precompute=False,
                                   copy=True)
    status = fields.Selection(STATUSES, default='draft', readonly=True, copy=False, tracking=True, index=True)
    quality = fields.Selection([('none', 'None'), ('red', 'Red'), ('yellow', 'Yellow'), ('green', 'Green')],
                               default='none', readonly=True, copy=False, tracking=True)
    error_message = fields.Char(readonly=True, copy=False)
    allow_multi = fields.Boolean(string='Allow Multi', readonly=True, copy=False)
    multi_action_id = fields.Many2one('ir.actions.act_window', readonly=True, copy=False, groups='base.group_system')
    messages_count = fields.Integer(compute='_compute_messages_count')
    preview_html = fields.Html(compute='_compute_preview_html', sanitize=False)

    _name_unique = models.UniqueIndex(
        "(account_id, template_name, lang_code) WHERE status NOT IN ('deleted') AND active IS TRUE",
        "This account already has a template with this technical name and language.")

    @api.model
    def _default_lang(self):
        lang = (self.env.lang or 'en_US')
        codes = {code for code, _label in LANGUAGES}
        return next((code for code in (lang, lang.split('_')[0]) if code in codes), 'en_US')

    @api.depends('name')
    def _compute_template_name(self):
        for template in self:
            if not template.template_name or (template.status == 'draft' and not template.template_uid):
                name = re.sub(r'[^a-z0-9]+', '_', (template.name or '').lower()).strip('_')[:480]
                # a name with no latin letters (an Arabic one) still needs a name for Meta
                name = name or (template.template_name if (template.template_name or '').startswith('template_')
                                else 'template_' + random_secrets.token_hex(4))
                template.template_name = template._nc_free_name(name) if template.name else False

    def _nc_free_name(self, name):
        """The name, or name_2, name_3... when this account already has it in this language."""
        self.ensure_one()
        taken = set(self.sudo().search([
            ('account_id', '=', self.account_id.id), ('lang_code', '=', self.lang_code), ('id', '!=', self._origin.id),
            ('template_name', '=like', name + '%')]).mapped('template_name'))
        return next(free for free in chain([name], (f'{name}_{i}' for i in count(2))) if free not in taken)

    @api.depends('body', 'header_type', 'header_text', 'variable_type', 'button_ids.button_type',
                 'button_ids.url_type', 'button_ids.name')
    def _compute_variable_ids(self):
        """One row per placeholder in use; a row whose placeholder is still there keeps what was chosen for it."""
        for template in self:
            wanted = [('body', key, False) for key in wa_text.placeholders(template.body)]
            if template.header_type == 'text':
                wanted += [('header', key, False) for key in wa_text.placeholders(template.header_text)]
            if template.header_type == 'location':
                wanted += [('location', key, False) for key in ('name', 'address', 'latitude', 'longitude')]
            wanted += [('button', button.name, button) for button in template.button_ids
                       if button.button_type == 'url' and button.url_type == 'dynamic']
            wanted = set((line, key) for line, key, _button in wanted)
            have = {(v.line_type, v.name): v for v in template.variable_ids}
            commands = [fields.Command.delete(v.id) if isinstance(v.id, int) else fields.Command.unlink(v.id)
                        for key, v in have.items() if key not in wanted]
            commands += [fields.Command.create({
                'line_type': line, 'name': key,
                'field_type': 'portal_url' if line == 'button' else 'free_text',
                'demo_value': self._nc_demo_value(line)})
                for line, key in sorted(wanted, key=str) if (line, key) not in have]
            template.variable_ids = commands

    @api.model
    def _nc_demo_value(self, line):
        return self.env['ir.config_parameter'].sudo().get_param('web.base.url', 'https://example.com') + '/my' \
            if line == 'button' else self.env._("Sample Value")

    def _compute_messages_count(self):
        counts = {t.id: n for t, n in self.env['ncollection.whatsapp.message'].sudo()._read_group(
            [('template_id', 'in', self.ids)], ['template_id'], ['__count'])}
        for template in self:
            template.messages_count = counts.get(template.id, 0)

    @api.depends('body', 'header_type', 'header_text', 'footer_text', 'button_ids', 'variable_ids.demo_value',
                 'header_attachment_ids')
    def _compute_preview_html(self):
        for template in self:
            values = {(v.line_type, v.name): v.demo_value for v in template.variable_ids}
            template.preview_html = template._nc_preview(values)

    # ------------------------------------------------------------ rules of Meta
    @api.constrains('body', 'header_type', 'header_text', 'footer_text', 'variable_type')
    def _check_texts(self):
        for template in self:
            template._nc_check_text(template.body, 1024, self.env._("Body"))
            if template.header_type == 'text':
                template._nc_check_text(template.header_text, 60, self.env._("Header"), most=1)
            if wa_text.ANY_BRACES.search(template.footer_text or ''):
                raise ValidationError(self.env._("The footer cannot contain placeholders."))

    def _nc_check_text(self, text, limit, label, most=None):
        self.ensure_one()
        text = text or ''
        if len(text) > limit:
            raise ValidationError(self.env._("%(part)s: at most %(limit)s characters.", part=label, limit=limit))
        keys = wa_text.placeholders(text)
        if {text.count('{{'), text.count('}}')} != {len(wa_text.PLACEHOLDER.findall(text))}:
            raise ValidationError(self.env._(
                "%s: a placeholder is written {{1}}, or {{customer_name}} with small letters, digits and underscores.",
                label))
        if self.variable_type == 'number' and (any(not k.isdigit() for k in keys)
                                               or sorted(map(int, keys)) != list(range(1, len(keys) + 1))):
            raise ValidationError(self.env._(
                "%s: number the placeholders {{1}}, {{2}}, {{3}}... without a gap.", label))
        if self.variable_type == 'name' and any(k.isdigit() for k in keys):
            raise ValidationError(self.env._("%s: this template uses names, for example {{customer_name}}.", label))
        if most is not None and len(keys) > most:
            raise ValidationError(self.env._("%s: only one placeholder is allowed.", label))

    @api.constrains('button_ids')
    def _check_buttons(self):
        for template in self:
            kinds = template.button_ids.mapped('button_type')
            if len(kinds) > 10 or kinds.count('url') > 2 or kinds.count('phone_number') > 1:
                raise ValidationError(self.env._(
                    "At most 10 buttons: 2 to a website, 1 that calls, and the rest quick replies."))
            if len(set(template.button_ids.mapped('name'))) != len(kinds):
                raise ValidationError(self.env._("Two buttons of a template cannot have the same text."))

    @api.constrains('template_name')
    def _check_template_name(self):
        for template in self:
            if template.template_name and not re.fullmatch(r'[a-z0-9_]{1,512}', template.template_name):
                raise ValidationError(self.env._(
                    "The technical name may only contain small letters, digits and underscores."))

    @api.constrains('phone_field', 'use_default_to', 'model_id')
    def _check_phone_field(self):
        for template in self:
            if template.phone_field and not template.use_default_to:
                self.env['ncollection.whatsapp.template.variable']._nc_check_path(template.model, template.phone_field)

    @api.constrains('header_attachment_ids', 'header_type')
    def _check_header_file(self):
        for template in self.filtered(lambda t: t.header_type in HEADER_FILES and t.header_attachment_ids):
            template._nc_check_file(template.header_attachment_ids.sudo())

    def _nc_check_file(self, attachments):
        kinds, limit = HEADER_FILES[self.header_type]
        if len(attachments) > 1:
            raise ValidationError(self.env._("A header holds one file."))
        if attachments.mimetype not in kinds or attachments.file_size > limit * MB:
            raise ValidationError(self.env._(
                "The header needs a file of type %(types)s, up to %(limit)s MB.",
                types=', '.join(k.split('/')[1].upper() for k in kinds), limit=limit))

    # ------------------------------------------------------------ life
    def write(self, vals):
        if FROZEN & set(vals) and not self.env.su:
            for template in self.filtered(lambda t: t.status not in EDITABLE):
                changed = [name for name in FROZEN & set(vals)
                           if template._fields[name].convert_to_write(template[name], template) != vals[name]]
                if changed:
                    raise UserError(self.env._(
                        "%s has already been sent to Meta. Reset it to draft to change its text.", template.name))
        result = super().write(vals)
        if 'model_id' in vals:
            self._nc_drop_action()
        return result

    def unlink(self):
        self._nc_drop_action()
        return super().unlink()

    def copy_data(self, default=None):
        return [{**vals, 'name': vals['name'] if (default or {}).get('name')
                 else self.env._("%s (copy)", vals['name'])}
                for vals in super().copy_data(default)]

    def _nc_forget_approval(self):
        self._nc_drop_action()
        self.write({'status': 'draft', 'template_uid': False, 'quality': 'none', 'error_message': False})

    def action_reset_to_draft(self):
        self.check_access('write')
        self._nc_drop_action()
        self.write({'status': 'draft', 'error_message': False})

    def action_submit(self):
        self.ensure_one()
        self.check_access('write')
        self.env['ncollection.whatsapp.account']._nc_check_licence()
        account = self.account_id
        if not account:
            raise UserError(self.env._("Create a WhatsApp Business Account first, then choose it on the template."))
        account._nc_check_complete()
        if self.status not in EDITABLE:
            raise UserError(self.env._("Only a draft can be submitted."))
        if not (self.body or '').strip():
            raise UserError(self.env._("Write the message first."))
        client = account._nc_client()
        try:
            values = self._nc_submission(client)
            if self.template_uid:
                answer = client.edit_template(self.template_uid, {
                    key: values[key] for key in ('category', 'components')})
                answer = {'status': answer.get('status') or 'PENDING'}
            else:
                answer = client.create_template(values)
        except GraphError as error:
            self.error_message = account._nc_error(error)[:500]
            # the reason stays on the form, so this is a warning and not an error that undoes it
            return account._nc_toast(self.error_message, 'danger')
        update = {'error_message': False, 'status': self._nc_status(answer.get('status'))}
        if answer.get('id'):
            update['template_uid'] = str(answer['id'])
        if (answer.get('category') or '').lower() in dict(self._fields['category'].selection):
            update['category'] = answer['category'].lower()
        self.sudo().write(update)
        return True

    @api.model
    def _nc_status(self, status):
        status = (status or 'pending').lower()
        return status if status in dict(STATUSES) else 'pending'

    def _nc_submission(self, client):
        """The template as Meta's form wants it, with a sample for every placeholder."""
        self.ensure_one()
        named = self.variable_type == 'name'
        demo = {(v.line_type, v.name): v.demo_value or self.env._("Sample Value") for v in self.variable_ids}
        components = []

        def sample(line, text, listed):
            keys = wa_text.placeholders(text)
            if not keys:
                return {}
            if named:
                return {'example': {f'{line}_text_named_params': [
                    {'param_name': k, 'example': demo[line, k]} for k in keys]}}
            values = [demo[line, k] for k in sorted(keys, key=int)]
            return {'example': {f'{line}_text': [values] if listed else values}}

        if self.header_type == 'text' and self.header_text:
            components.append({'type': 'HEADER', 'format': 'TEXT', 'text': self.header_text,
                               **sample('header', self.header_text, False)})
        elif self.header_type in HEADER_FILES:
            name, mimetype, content = self._nc_sample_file()
            components.append({'type': 'HEADER', 'format': self.header_type.upper(), 'example': {
                'header_handle': [client.upload_sample(name, mimetype, content)]}})
        elif self.header_type == 'location':
            components.append({'type': 'HEADER', 'format': 'LOCATION'})
        components.append({'type': 'BODY', 'text': self.body, **sample('body', self.body, True)})
        if self.footer_text:
            components.append({'type': 'FOOTER', 'text': self.footer_text})
        if self.button_ids:
            components.append({'type': 'BUTTONS', 'buttons': [b._nc_submission() for b in self._nc_buttons()]})
        return {'name': self.template_name, 'language': self.lang_code, 'category': self.category.upper(),
                'parameter_format': 'NAMED' if named else 'POSITIONAL', 'components': components}

    def _nc_buttons(self):
        """Quick replies first: Meta wants them together."""
        return self.button_ids.sorted(lambda b: (b.button_type != 'quick_reply', b.sequence, b.id))

    def _nc_sample_file(self):
        if self.header_attachment_ids:
            attachment = self.header_attachment_ids.sudo()[0]
            return attachment.name, attachment.mimetype, attachment.raw
        if self.header_type == 'document' and self.report_id:
            invoice = self.model == 'account.move'
            domain = [('move_type', '=', 'out_invoice'), ('state', '=', 'posted')] if invoice else []
            record = self.env[self.model].search(domain, limit=1)
            if not record:
                raise UserError(self.env._("Create one document first: Meta wants to see an example of the PDF."))
            return self._nc_report(record)
        raise UserError(self.env._("Add an example file for the header."))

    # ------------------------------------------------------------ what Meta says
    def _nc_update_from_meta(self, data):
        self.ensure_one()
        quality = ((data.get('quality_score') or {}).get('score') or '').lower()
        reason = data.get('rejected_reason')
        values = {
            'template_uid': str(data['id']), 'status': self._nc_status(data.get('status')),
            'quality': quality if quality in ('red', 'yellow', 'green') else 'none',
            'error_message': reason if reason and reason != 'NONE' else False,
        }
        if (data.get('category') or '').lower() in dict(self._fields['category'].selection):
            values['category'] = data['category'].lower()
        self.sudo().write({k: v for k, v in values.items() if self[k] != v})

    @api.model
    def _nc_create_from_meta(self, account, data):
        """A template written in Meta's own page, brought here. One we cannot represent is left out."""
        if data.get('language') not in dict(LANGUAGES):
            return self
        values = {
            'name': data['name'].replace('_', ' ').title(), 'template_name': data['name'], 'account_id': account.id,
            'lang_code': data['language'], 'footer_text': False,
            'variable_type': 'name' if data.get('parameter_format') == 'NAMED' else 'number',
        }
        samples, buttons = {}, []
        for part in data.get('components') or []:
            kind, example = part.get('type'), part.get('example') or {}
            if kind == 'BODY':
                values['body'] = part.get('text')
                samples.update({('body', str(i + 1)): v for i, v in enumerate((example.get('body_text') or [[]])[0])})
                samples.update({('body', p.get('param_name')): p.get('example')
                                for p in example.get('body_text_named_params') or []})
            elif kind == 'HEADER':
                header = (part.get('format') or 'none').lower()
                if header not in dict(self._fields['header_type'].selection):
                    return self
                values.update(header_type=header, header_text=part.get('text'))
                samples.update({('header', str(i + 1)): v for i, v in enumerate(example.get('header_text') or [])})
            elif kind == 'FOOTER':
                values['footer_text'] = part.get('text')
            elif kind == 'BUTTONS':
                buttons = [self.env['ncollection.whatsapp.template.button']._nc_from_meta(b)
                           for b in part.get('buttons') or []]
        if not values.get('body') or not all(buttons):
            return self
        try:
            with self.env.cr.savepoint():
                template = self.sudo().create({**values, 'button_ids': [fields.Command.create(b) for b in buttons]})
                for variable in template.variable_ids:
                    if samples.get((variable.line_type, variable.name)):
                        variable.demo_value = samples[variable.line_type, variable.name]
                template._nc_update_from_meta(data)
        except (UserError, ValueError, KeyError) as error:
            _logger.info("whatsapp: the template %s of Meta is not one this module can use (%s)", data['id'], error)
            return self
        return template

    # ------------------------------------------------------------ a document's message
    @api.model
    def _nc_can_use_on(self, model_name):
        """The templates this person may send from that kind of document, for the company at hand."""
        accounts = self.env['ncollection.whatsapp.account'].sudo().search([])
        return self.search([
            ('model', '=', model_name), ('status', '=', 'approved'), ('account_id', 'in', accounts.ids)])

    def _nc_number(self, record):
        """(number, partner, what was written): the first two are false when there is nothing usable."""
        self.ensure_one()
        partner = self._nc_partner(record)
        raw = False
        if not self.use_default_to and self.phone_field:
            value = self.env['ncollection.whatsapp.template.variable']._nc_follow(record, self.phone_field)
            raw = value if isinstance(value, str) else False
        elif record._name == 'discuss.channel':
            raw = record.sudo().nc_wa_number
        else:
            for owner in (partner, record):
                for name in ('nc_whatsapp', 'mobile', 'phone', 'partner_phone', 'contact_phone'):
                    if not raw and owner and name in owner._fields and owner._fields[name].type == 'char':
                        raw = owner[name]
        return wa_number(self.env, raw, record_country(record)), partner, raw

    @api.model
    def _nc_partner(self, record):
        if record._name == 'res.partner':
            return record
        if record._name == 'discuss.channel':
            return record.sudo().nc_wa_partner_id
        for name in ('partner_id', 'customer_id', 'employee_id'):
            if name in record._fields and record._fields[name].comodel_name == 'res.partner' and record[name]:
                return record[name]
        return self.env['res.partner']

    def _nc_values(self, record, typed=None):
        """{(line, key): text} for one document. ``typed``: what the sender wrote for the free texts."""
        self.ensure_one()
        typed = typed or {}
        values = {}
        for variable in self.variable_ids:
            key = (variable.line_type, variable.name)
            value = wa_text.one_line(typed.get(key) or variable._nc_value(record))
            # Meta refuses an empty value: a document without a due date says "-" there
            values[key] = value or ('-' if variable.line_type in ('body', 'header')
                                    and variable.field_type != 'free_text' else '')
        return values

    def _nc_text(self, values):
        self.ensure_one()
        body = wa_text.fill(self.body, {key: value for (line, key), value in values.items() if line == 'body'})
        header = wa_text.fill(self.header_text, {key: value for (line, key), value in values.items()
                                                 if line == 'header'}) if self.header_type == 'text' else ''
        return header, body

    def _nc_report(self, record):
        report = self.report_id.sudo()
        content, _kind = self.env['ir.actions.report'].with_context(
            lang=self._nc_partner(record).lang or self.env.lang)._render_qweb_pdf(report, record.ids)
        name = record.display_name
        if report.print_report_name:
            name = safe_eval(report.print_report_name, {'object': record, 'time': time})
        return re.sub(r'[\\/:*?"<>|]+', '-', f'{name}') + '.pdf', 'application/pdf', content

    def _nc_header_file(self, record, chosen=None):
        """(name, type, content) of the header's file, or nothing. The sender's file wins, then the document's PDF."""
        self.ensure_one()
        if self.header_type not in HEADER_FILES:
            return None
        if chosen:
            self._nc_check_file(chosen)
            return chosen.name, chosen.mimetype, chosen.raw
        if self.header_type == 'document' and self.report_id:
            return self._nc_report(record)
        if self.header_attachment_ids:
            attachment = self.header_attachment_ids.sudo()[0]
            return attachment.name, attachment.mimetype, attachment.raw
        raise UserError(self.env._("%s needs a file in its header.", self.name))

    def _nc_payload(self, values, file_name=None):
        """The message for Meta. '@media' is replaced by the uploaded file when it is sent."""
        self.ensure_one()
        named = self.variable_type == 'name'

        def parameters(line, text):
            keys = wa_text.placeholders(text)
            if not named:
                keys = sorted(keys, key=int)
            return [{'type': 'text', 'text': values.get((line, key)) or '-',
                     **({'parameter_name': key} if named else {})} for key in keys]

        components = []
        if self.header_type == 'text' and wa_text.placeholders(self.header_text):
            components.append({'type': 'header', 'parameters': parameters('header', self.header_text)})
        elif self.header_type in HEADER_FILES:
            media = {'id': '@media'}
            if self.header_type == 'document':
                media['filename'] = file_name or 'document.pdf'
            components.append({'type': 'header', 'parameters': [{'type': self.header_type, self.header_type: media}]})
        elif self.header_type == 'location':
            place = {key: values.get(('location', key)) or '' for key in ('name', 'address', 'latitude', 'longitude')}
            try:
                float(place['latitude']), float(place['longitude'])
            except ValueError as error:
                raise UserError(self.env._("The location needs a latitude and a longitude.")) from error
            components.append({'type': 'header', 'parameters': [{'type': 'location', 'location': place}]})
        if wa_text.placeholders(self.body):
            components.append({'type': 'body', 'parameters': parameters('body', self.body)})
        for index, button in enumerate(self._nc_buttons()):
            if button.button_type == 'url' and button.url_type == 'dynamic':
                components.append({'type': 'button', 'sub_type': 'url', 'index': str(index), 'parameters': [
                    {'type': 'text', 'text': button._nc_suffix(values.get(('button', button.name)) or '')}]})
            elif button.button_type == 'quick_reply':
                components.append({'type': 'button', 'sub_type': 'quick_reply', 'index': str(index),
                                   'parameters': [{'type': 'payload', 'payload': button.name}]})
        return {'type': 'template', 'template': {
            'name': self.template_name, 'language': {'code': self.lang_code}, 'components': components}}

    # ------------------------------------------------------------ pictures of it
    def _nc_preview(self, values, file_name=None):
        self.ensure_one()
        header, body = self._nc_text(values)
        return self._nc_bubble(self.header_type, header, body, self.footer_text, [
            (b.button_type, b.name) for b in self._nc_buttons()], file_name)

    @api.model
    def _nc_bubble(self, header_type, header, body, footer, buttons, file_name=None):
        icons = {'image': 'fa-picture-o', 'video': 'fa-play-circle', 'document': 'fa-file-pdf-o',
                 'location': 'fa-map-marker'}
        parts = [Markup()]
        if header_type in icons:
            parts.append(Markup('<div class="nc_wa_media"><i class="fa %s"></i><span>%s</span></div>') % (
                icons[header_type], file_name or ''))
        if header_type == 'text' and header:
            parts.append(Markup('<div class="nc_wa_head" dir="auto">%s</div>') % header)
        parts.append(Markup('<div class="nc_wa_body" dir="auto">%s</div>') % wa_text.to_html(body))
        if footer:
            parts.append(Markup('<div class="nc_wa_foot" dir="auto">%s</div>') % footer)
        parts.append(Markup('<div class="nc_wa_time">%s</div>') % '10:00')
        signs = {'url': 'fa-external-link', 'phone_number': 'fa-phone', 'quick_reply': 'fa-reply',
                 'list': 'fa-list-ul'}
        rows = Markup().join(Markup('<div class="nc_wa_button"><i class="fa %s"></i> %s</div>') % (
            signs.get(kind, 'fa-reply'), name) for kind, name in buttons if name)
        return Markup('<div class="nc_wa_phone"><div class="nc_wa_bubble">%s</div>%s</div>') % (
            Markup().join(parts), rows)

    def _nc_chatter_body(self, values):
        """What the document's history shows."""
        header, body = self._nc_text(values)
        out = Markup('<b>%s</b><br>') % header if header else Markup()
        out += wa_text.to_html(body)
        if self.footer_text:
            out += Markup('<br><span class="text-muted">%s</span>') % self.footer_text
        buttons = [b.name for b in self._nc_buttons()]
        if buttons:
            out += Markup('<div dir="auto" class="text-muted mt-1">[%s]</div>') % html_escape('] ['.join(buttons))
        return Markup('<div dir="auto">%s</div>') % out

    # ------------------------------------------------------------ buttons
    def action_preview(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Template Preview"), 'res_model': self._name,
                'res_id': self.id, 'view_mode': 'form', 'target': 'new',
                'views': [(self.env.ref('ncollection_whatsapp.view_template_preview').id, 'form')]}

    def action_open_messages(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('ncollection_whatsapp.action_message')
        return {**action, 'domain': [('template_id', '=', self.id)], 'context': {}}

    def action_allow_multi(self):
        """Offer the template in the Actions menu of the documents' list."""
        self.check_access('write')
        for template in self.filtered(lambda t: t.status == 'approved' and not t.allow_multi):
            Action = self.env['ir.actions.act_window'].sudo()
            template.sudo().write({'allow_multi': True, 'multi_action_id': Action.create({
                'name': self.env._("WhatsApp: %s", template.name), 'res_model': 'ncollection.whatsapp.composer',
                'binding_model_id': template.model_id.id, 'binding_view_types': 'list', 'view_mode': 'form',
                'target': 'new', 'context': {'default_template_id': template.id, 'default_batch': True},
            }).id})
        self.env.registry.clear_cache()

    def action_disallow_multi(self):
        self.check_access('write')
        self._nc_drop_action()

    def _nc_drop_action(self):
        templates = self.sudo().filtered('allow_multi')
        templates.multi_action_id.unlink()
        templates.allow_multi = False
