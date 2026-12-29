# -*- coding: utf-8 -*-
"""The placeholders and the buttons of a template."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_date, format_datetime, formatLang, html2plaintext

from ..lib import text as wa_text
from .phone import wa_number

# a path may end on one of these; a file, a list or a property never goes into a sentence
_KINDS = {'char', 'text', 'html', 'integer', 'float', 'monetary', 'date', 'datetime', 'selection', 'many2one',
          'boolean', 'reference'}
# models that hold configuration or credentials are not what a customer's message is about
_CLOSED = ('ir.', 'ncollection.whatsapp.', 'ncollection.einvoice', 'fetchmail.', 'auth', 'payment.provider')
_OPEN_USER_FIELDS = {'name', 'email', 'phone', 'partner_id', 'signature', 'display_name'}


class WhatsappTemplateVariable(models.Model):
    _name = 'ncollection.whatsapp.template.variable'
    _description = 'WhatsApp Template Variable'
    _order = 'line_type desc, name, id'

    template_id = fields.Many2one('ncollection.whatsapp.template', required=True, ondelete='cascade', index=True)
    model = fields.Char(related='template_id.model')
    name = fields.Char(required=True, readonly=True)
    line_type = fields.Selection([('header', 'Header'), ('location', 'Location'), ('body', 'Body'),
                                  ('button', 'Button')], required=True, readonly=True, default='body')
    label = fields.Char(string='Name', compute='_compute_label')
    field_type = fields.Selection([
        ('user_name', 'User Name'), ('user_mobile', 'User Phone'), ('company_name', 'Company Name'),
        ('free_text', 'Free Text'),
        ('portal_url', 'Portal Link'), ('field', 'Field of Model')], string='Type', required=True, default='free_text',
        help="Free text is typed by the person who sends the message.")
    field_name = fields.Char(string='Field', help="For example partner_id or currency_id.symbol.")
    demo_value = fields.Char(string='Sample Value', required=True, default='Sample Value')

    _place_unique = models.Constraint('UNIQUE(template_id, line_type, name)', "Each placeholder has one row.")

    @api.depends('name', 'line_type')
    def _compute_label(self):
        kinds = dict(self._fields['line_type']._description_selection(self.env))
        for variable in self:
            mark = '{{%s}}' % variable.name if variable.line_type in ('body', 'header') else variable.name
            variable.label = f'{kinds.get(variable.line_type)} - {mark}'

    @api.constrains('field_type', 'field_name', 'template_id')
    def _check_field_name(self):
        for variable in self:
            if variable.field_type == 'field':
                if not variable.field_name:
                    raise ValidationError(self.env._("%s: choose the field.", variable.label))
                self._nc_check_path(variable.template_id.model, variable.field_name)
            if variable.field_type == 'portal_url' and variable.template_id.model \
                    and 'access_url' not in self.env[variable.template_id.model]._fields \
                    and variable.line_type != 'button':
                raise ValidationError(self.env._("%s: these documents have no page for the customer.", variable.label))

    @api.model
    def _nc_check_path(self, model_name, path):
        """The path exists, ends on something that can be written in a sentence, and is open to who chose it."""
        model = self.env[model_name]
        parts = (path or '').split('.')
        for index, part in enumerate(parts):
            field = model._fields.get(part)
            closed = field and (not model._has_field_access(field, 'read')
                                or (model._name == 'res.users' and part not in _OPEN_USER_FIELDS))
            if not field or closed or model._name.startswith(_CLOSED):
                raise ValidationError(self.env._("The field %(path)s cannot be used on %(model)s.",
                                                 path=path, model=self.env[model_name]._description))
            if index == len(parts) - 1:
                if field.type not in _KINDS:
                    raise ValidationError(self.env._("The field %s is a list or a file; choose a text, a number or a "
                                                     "date.", path))
            elif not field.comodel_name:
                raise ValidationError(self.env._("The field %s does not lead anywhere.", path))
            else:
                model = self.env[field.comodel_name]

    @api.model
    def _nc_follow(self, record, path):
        value = record
        for part in path.split('.'):
            if part not in value._fields:
                return False
            value = value[:1][part]
        return value

    def _nc_value(self, record):
        """The text for one document, in the template's language, read with the rights of who sends it."""
        self.ensure_one()
        user = self.env.user
        if self.field_type == 'user_name':
            return user.name
        if self.field_type == 'user_mobile':
            return user.partner_id.phone or ''
        if self.field_type == 'company_name':
            company = record.company_id if 'company_id' in record._fields else False
            return (company or self.env.company).name
        if self.field_type == 'portal_url':
            if 'access_url' in record._fields and hasattr(record, '_get_share_url'):
                return record.get_base_url().rstrip('/') + record._get_share_url(redirect=True)
            return record.get_base_url().rstrip('/') + '/my'
        if self.field_type != 'field' or not self.field_name:
            return ''
        record = record.with_context(lang=self._nc_lang())
        *way, last = self.field_name.split('.')
        owner = record
        for part in way:
            owner = owner[:1][part]
        owner = owner[:1]
        if not owner:
            return ''
        return self._nc_format(owner, last)

    def _nc_lang(self):
        code = self.template_id.lang_code
        installed = [lang for lang, _name in self.env['res.lang'].get_installed()]
        return next((lang for lang in installed if lang == code or lang.split('_')[0] == code.split('_')[0]),
                    self.env.lang or 'en_US')

    @api.model
    def _nc_format(self, owner, name):
        field, value, env = owner._fields[name], owner[name], owner.env
        if field.type == 'boolean':
            return env._("Yes") if value else env._("No")
        if field.type in ('integer', 'float', 'monetary'):
            digits = 2
            if field.type == 'integer':
                return str(value)
            if field.type == 'monetary':
                currency = owner[field.get_currency_field(owner)]
                digits = currency.decimal_places if currency else 2
            elif field.get_digits(env):
                digits = field.get_digits(env)[1]
            return formatLang(env, value, digits=digits)
        if not value:
            return ''
        if field.type == 'date':
            return format_date(env, value)
        if field.type == 'datetime':
            return format_datetime(env, value, dt_format='short')
        if field.type == 'selection':
            return dict(field._description_selection(env)).get(value, value)
        if field.type in ('many2one', 'reference'):
            return value.sudo().display_name      # a name on a document one may read, as Odoo shows it
        return html2plaintext(value) if field.type == 'html' else value


class WhatsappTemplateButton(models.Model):
    _name = 'ncollection.whatsapp.template.button'
    _description = 'WhatsApp Template Button'
    _order = 'sequence, id'

    template_id = fields.Many2one('ncollection.whatsapp.template', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Button Text', required=True, size=25)
    button_type = fields.Selection([('url', 'Visit Website'), ('quick_reply', 'Quick Reply'),
                                    ('phone_number', 'Call Number')], string='Type', required=True,
                                   default='quick_reply')
    call_number = fields.Char()
    website_url = fields.Char(string='Website URL')
    url_type = fields.Selection([('static', 'Static'), ('dynamic', 'Dynamic')], default='static',
                                help="Dynamic: the end of the address is filled in for each document.")

    @api.constrains('button_type', 'website_url', 'call_number')
    def _check_target(self):
        for button in self:
            if button.button_type == 'url' and not (button.website_url or '').startswith(('https://', 'http://')):
                raise ValidationError(self.env._("%s: the address starts with https://", button.name))
            if button.button_type == 'phone_number' and not wa_number(self.env, button.call_number):
                raise ValidationError(self.env._("%s: write the number with its country code.", button.name))
            if wa_text.ANY_BRACES.search(button.name or ''):
                raise ValidationError(self.env._("The text of a button cannot contain placeholders."))

    def _nc_base(self):
        return (self.website_url or '').split('{{')[0]

    def _nc_suffix(self, value):
        base = self._nc_base()
        rest = value[len(base):] if value.startswith(base) else value
        return rest.lstrip('/' if base.endswith('/') else '') or '-'

    def _nc_submission(self):
        self.ensure_one()
        if self.button_type == 'phone_number':
            return {'type': 'PHONE_NUMBER', 'text': self.name, 'phone_number': wa_number(self.env, self.call_number)}
        if self.button_type == 'quick_reply':
            return {'type': 'QUICK_REPLY', 'text': self.name}
        if self.url_type == 'static':
            return {'type': 'URL', 'text': self.name, 'url': self.website_url}
        demo = self.template_id.variable_ids.filtered(
            lambda v: v.line_type == 'button' and v.name == self.name).demo_value or ''
        base = self._nc_base()
        return {'type': 'URL', 'text': self.name, 'url': base + '{{1}}',
                'example': [demo if demo.startswith(base) else base + demo.lstrip('/')]}

    @api.model
    def _nc_from_meta(self, data):
        kind = (data.get('type') or '').lower()
        if kind not in ('url', 'quick_reply', 'phone_number') or not data.get('text'):
            return None
        url = data.get('url') or ''
        return {'name': data['text'], 'button_type': kind, 'call_number': data.get('phone_number'),
                'website_url': url.split('{{')[0] or False, 'url_type': 'dynamic' if '{{' in url else 'static'}
