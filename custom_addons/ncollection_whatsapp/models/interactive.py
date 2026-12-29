# -*- coding: utf-8 -*-
"""Interactive messages: a list, up to three reply buttons, or one link button. Meta approves nothing here; they can
only be sent inside an open conversation (24 hours from the customer's last message)."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from ..lib import text as wa_text


class WhatsappInteractive(models.Model):
    _name = 'ncollection.whatsapp.interactive'
    _description = 'WhatsApp Interactive Template'
    _order = 'sequence, id'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    interactive_type = fields.Selection([
        ('list', 'List of detailed options'), ('button', 'List of replies'), ('cta_url', 'Call-to-action button')],
        string='Type', required=True, default='button')
    user_ids = fields.Many2many('res.users', string='Users', domain=[('share', '=', False)],
                                help="Who may send it. Empty: everyone.")
    header_type = fields.Selection([('none', 'None'), ('text', 'Text'), ('image', 'Image'), ('video', 'Video'),
                                    ('document', 'Document')], required=True, default='none')
    header_text = fields.Char(size=60)
    header_attachment_ids = fields.Many2many('ir.attachment', 'ncollection_whatsapp_interactive_attachment_rel',
                                             string='File', copy=False, bypass_search_access=True)
    body = fields.Text(required=True)
    footer_text = fields.Char(string='Footer', size=60)
    button_label = fields.Char(size=20, default=lambda self: self.env._("Choose"),
                               help="The button that opens the list.")
    button_ids = fields.One2many('ncollection.whatsapp.interactive.button', 'interactive_id', string='Buttons',
                                 copy=True)
    preview_html = fields.Html(compute='_compute_preview_html', sanitize=False)

    @api.constrains('interactive_type', 'button_ids', 'body', 'header_type', 'header_attachment_ids', 'button_label')
    def _check_limits(self):
        for item in self:
            options = item.button_ids.filtered(lambda b: b.button_type != 'section')
            if not options:
                raise ValidationError(self.env._("%s: add at least one button.", item.name))
            if item.interactive_type == 'button' and len(options) > 3:
                raise ValidationError(self.env._("A list of replies has at most 3 buttons."))
            if item.interactive_type == 'cta_url' and (len(options) != 1 or not options.url):
                raise ValidationError(self.env._("A call-to-action has one button with an address."))
            if item.interactive_type == 'list':
                sections = item.button_ids - options
                if len(options) > 10 or len(sections) > 10:
                    raise ValidationError(self.env._("A list has at most 10 options."))
                if len(sections) and item._nc_ordered()[0].button_type != 'section':
                    raise ValidationError(self.env._("Start the list with a section, or use none."))
                if item.header_type not in ('none', 'text'):
                    raise ValidationError(self.env._("The header of a list can only be a text."))
                if not item.button_label:
                    raise ValidationError(self.env._("Give the list a button label."))
            if len(item.body or '') > (4096 if item.interactive_type == 'list' else 1024):
                raise ValidationError(self.env._("%s: the message is too long.", item.name))
            limit = 24 if item.interactive_type == 'list' else 20
            if any(len(b.name) > limit for b in item.button_ids):
                raise ValidationError(self.env._("A button's text has at most %s characters.", limit))
            if item.header_type in ('image', 'video', 'document'):
                if len(item.header_attachment_ids) != 1:
                    raise ValidationError(self.env._("Add one file for the header."))
                self.env['ncollection.whatsapp.template'].new(
                    {'header_type': item.header_type})._nc_check_file(item.header_attachment_ids.sudo())

    def _nc_ordered(self):
        return self.button_ids.sorted(lambda b: (b.sequence, b.id))

    @api.depends('interactive_type', 'body', 'header_type', 'header_text', 'footer_text', 'button_label',
                 'button_ids.name')
    def _compute_preview_html(self):
        kinds = {'list': 'list', 'cta_url': 'url', 'button': 'quick_reply'}
        for item in self:
            names = [item.button_label] if item.interactive_type == 'list' else item.button_ids.mapped('name')
            item.preview_html = self.env['ncollection.whatsapp.template']._nc_bubble(
                item.header_type, item.header_text, item.body, item.footer_text,
                [(kinds.get(item.interactive_type), name) for name in names])

    def _nc_payload(self):
        self.ensure_one()
        buttons = self._nc_ordered()
        data = {'type': self.interactive_type, 'body': {'text': self.body}}
        if self.footer_text:
            data['footer'] = {'text': self.footer_text}
        if self.header_type == 'text' and self.header_text:
            data['header'] = {'type': 'text', 'text': self.header_text}
        elif self.header_type not in ('none', 'text'):
            media = {'id': '@media'}
            if self.header_type == 'document':
                media['filename'] = self.header_attachment_ids.sudo().name
            data['header'] = {'type': self.header_type, self.header_type: media}
        if self.interactive_type == 'button':
            data['action'] = {'buttons': [{'type': 'reply', 'reply': {'id': str(b.id), 'title': b.name}}
                                          for b in buttons]}
        elif self.interactive_type == 'cta_url':
            button = buttons.filtered('url')[:1]
            data['action'] = {'name': 'cta_url', 'parameters': {'display_text': button.name, 'url': button.url}}
        else:
            sections = []
            for button in buttons:
                if button.button_type == 'section' or not sections:
                    sections.append({'title': button.name if button.button_type == 'section' else '', 'rows': []})
                if button.button_type != 'section':
                    row = {'id': str(button.id), 'title': button.name}
                    sections[-1]['rows'].append(
                        {**row, 'description': button.description} if button.description else row)
            sections = [{k: v for k, v in s.items() if v} for s in sections if s['rows']]
            data['action'] = {'button': self.button_label, 'sections': sections}
        return {'type': 'interactive', 'interactive': data}

    def _nc_chatter_body(self):
        self.ensure_one()
        Template = self.env['ncollection.whatsapp.template']
        shadow = Template.new({'body': self.body, 'header_type': 'text' if self.header_text else 'none',
                               'header_text': self.header_text, 'footer_text': self.footer_text})
        body = shadow._nc_chatter_body({})
        names = [b.name for b in self._nc_ordered() if b.button_type != 'section']
        return body + wa_text.to_html('\n[' + '] ['.join(names) + ']')

    def action_preview(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Template Preview"), 'res_model': self._name,
                'res_id': self.id, 'view_mode': 'form', 'target': 'new',
                'views': [(self.env.ref('ncollection_whatsapp.view_interactive_preview').id, 'form')]}


class WhatsappInteractiveButton(models.Model):
    _name = 'ncollection.whatsapp.interactive.button'
    _description = 'WhatsApp Interactive Button'
    _order = 'sequence, id'

    interactive_id = fields.Many2one('ncollection.whatsapp.interactive', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Text', required=True, size=24)
    button_type = fields.Selection([('option', 'Option'), ('section', 'Section title')], required=True,
                                   default='option',
                                   string='Kind')
    description = fields.Char(size=72)
    url = fields.Char(string='Website URL')

    @api.constrains('url')
    def _check_url(self):
        for button in self:
            if button.url and not button.url.startswith(('https://', 'http://')):
                raise ValidationError(self.env._("%s: the address starts with https://", button.name))
