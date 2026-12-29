# -*- coding: utf-8 -*-
"""Send a template from one document, or from many."""
import json
import logging

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models.phone import record_country, wa_number

_logger = logging.getLogger(__name__)

FREE = 10
MAX_BATCH = 2000


class WhatsappComposer(models.TransientModel):
    _name = 'ncollection.whatsapp.composer'
    _description = 'Send WhatsApp Message'

    res_model = fields.Char(string='Document Model', required=True)
    res_ids = fields.Char(string='Documents', required=True)
    batch = fields.Boolean(compute='_compute_batch')
    record_count = fields.Integer(compute='_compute_batch')
    template_id = fields.Many2one('ncollection.whatsapp.template', string='Template', required=True,
                                  domain="[('id', 'in', allowed_template_ids)]")
    allowed_template_ids = fields.Many2many('ncollection.whatsapp.template', compute='_compute_allowed_template_ids')
    phone = fields.Char(compute='_compute_phone', store=True, readonly=False)
    header_type = fields.Selection(related='template_id.header_type')
    attachment_ids = fields.Many2many('ir.attachment', 'ncollection_whatsapp_composer_attachment_rel', string='File')
    needs_file = fields.Boolean(compute='_compute_free')
    free_count = fields.Integer(compute='_compute_free')
    free_1 = fields.Char(string='Text 1')
    free_2 = fields.Char(string='Text 2')
    free_3 = fields.Char(string='Text 3')
    free_4 = fields.Char(string='Text 4')
    free_5 = fields.Char(string='Text 5')
    free_6 = fields.Char(string='Text 6')
    free_7 = fields.Char(string='Text 7')
    free_8 = fields.Char(string='Text 8')
    free_9 = fields.Char(string='Text 9')
    free_10 = fields.Char(string='Text 10')
    free_help = fields.Char(compute='_compute_free')
    preview_html = fields.Html(compute='_compute_preview_html', sanitize=False)
    invalid_count = fields.Integer(compute='_compute_numbers')
    blocked_count = fields.Integer(compute='_compute_numbers')
    test_mode = fields.Boolean(compute='_compute_test_mode')

    # ------------------------------------------------------------ what it is about
    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        context = self.env.context
        model = values.get('res_model') or context.get('active_model')
        ids = context.get('active_ids') or ([context['active_id']] if context.get('active_id') else [])
        if model and 'res_model' in fields_list:
            values['res_model'] = model
        if ids and not values.get('res_ids'):
            values['res_ids'] = json.dumps(ids)
        if model and not values.get('template_id'):
            values['template_id'] = self._nc_first_template(model, ids).id
        return values

    @api.model
    def _nc_first_template(self, model, ids):
        """In the customer's language when there is one, else in the sender's."""
        templates = self._nc_templates(model)
        record = self.env[model].browse(ids if len(ids) == 1 else []).exists()
        if record:
            record.check_access('read')
        for lang in (templates[:1]._nc_partner(record).lang if record and templates else False, self.env.user.lang):
            code = (lang or '').split('_')[0]
            found = templates.filtered(lambda t, c=code: c and t.lang_code.split('_')[0] == c)
            if found:
                return found[0]
        return templates[:1]

    @api.model
    def _nc_templates(self, model):
        self.env['ncollection.whatsapp.account']._nc_check_licence()
        if model not in self.env or not hasattr(self.env[model], 'message_post'):
            raise UserError(self.env._("WhatsApp messages cannot be sent from these documents."))
        return self.env['ncollection.whatsapp.template']._nc_can_use_on(model)

    def _nc_records(self):
        """The documents, each checked against the rights of who sends."""
        self.ensure_one()
        try:
            ids = [int(i) for i in json.loads(self.res_ids or '[]')]
        except (ValueError, TypeError) as error:
            raise UserError(self.env._("There is no document to send.")) from error
        records = self.env[self.res_model].browse(ids[:MAX_BATCH + 1]).exists()
        if len(records) > MAX_BATCH:
            raise UserError(self.env._("Send to at most %s documents at a time.", MAX_BATCH))
        records.check_access('read')
        return records

    @api.depends('res_ids', 'res_model')
    def _compute_batch(self):
        for composer in self:
            composer.record_count = len(composer._nc_records()) if composer.res_ids and composer.res_model else 0
            composer.batch = composer.record_count > 1

    @api.depends('res_model')
    def _compute_allowed_template_ids(self):
        for composer in self:
            composer.allowed_template_ids = composer._nc_templates(composer.res_model) if composer.res_model else False

    @api.depends('template_id', 'res_ids')
    def _compute_phone(self):
        for composer in self:
            if composer.template_id and not composer.batch and composer.res_ids:
                number, _partner, raw = composer.template_id._nc_number(composer._nc_records())
                composer.phone = number or raw
            else:
                composer.phone = False

    @api.depends('template_id')
    def _compute_test_mode(self):
        for composer in self:
            composer.test_mode = composer.template_id.sudo().account_id.mode == 'test'

    def _nc_free_variables(self):
        order = {'header': 0, 'location': 1, 'body': 2, 'button': 3}
        return self.template_id.variable_ids.filtered(lambda v: v.field_type == 'free_text').sorted(
            lambda v: (order[v.line_type], int(v.name) if v.name.isdigit() else 0, v.name))[:FREE]

    @api.depends('template_id')
    def _compute_free(self):
        for composer in self:
            free = composer._nc_free_variables()
            template = composer.template_id
            composer.free_count = len(free)
            composer.free_help = '   '.join(f'{i + 1}: {v.label}' for i, v in enumerate(free))
            composer.needs_file = template.header_type in ('image', 'video', 'document') \
                and not template.sudo().header_attachment_ids and not template.report_id

    @api.depends('template_id', 'phone', 'res_ids')
    def _compute_numbers(self):
        for composer in self:
            composer.invalid_count = composer.blocked_count = 0
            if not composer.template_id or not composer.res_ids:
                continue
            numbers = composer._nc_numbers()
            composer.invalid_count = sum(1 for number, _partner, _raw in numbers.values() if not number)
            composer.blocked_count = len(self.env['ncollection.whatsapp.blocklist']._nc_blocked(
                composer.template_id.sudo().account_id, [n for n, _p, _r in numbers.values() if n]))

    def _nc_numbers(self):
        """{record: (number, partner, what was written)}; the number typed in the window wins for one document."""
        self.ensure_one()
        records = self._nc_records()
        numbers = {record: self.template_id._nc_number(record) for record in records}
        if not self.batch and self.phone and records:
            numbers[records] = self._nc_target(self.template_id, records, self.phone)[1]
        return numbers

    @api.model
    def _nc_target(self, template, record, phone):
        """One document and the number someone typed for it."""
        partner = template._nc_number(record)[1]
        return record, (wa_number(self.env, phone, record_country(record)), partner, phone)

    def _nc_typed(self):
        return {(v.line_type, v.name): self[f'free_{i + 1}'] for i, v in enumerate(self._nc_free_variables())}

    @api.depends('template_id', 'res_ids', 'attachment_ids', *(f'free_{i + 1}' for i in range(FREE)))
    def _compute_preview_html(self):
        for composer in self:
            composer.preview_html = False
            if composer.template_id and composer.res_ids:
                values = composer.template_id._nc_values(composer._nc_records()[:1], composer._nc_typed())
                shown = {key: value or '{{%s}}' % key[1] for key, value in values.items()}
                composer.preview_html = composer.template_id._nc_preview(shown, composer.attachment_ids[:1].name)

    # ------------------------------------------------------------ sending
    def action_send(self):
        self.ensure_one()
        numbers = self._nc_numbers()
        if not self.batch:
            number = next(iter(numbers.values()))[0] if numbers else False
            if not number:
                raise UserError(self.env._(
                    "Invalid number: make sure to set a country on the Contact or to specify the country code."))
            if self.blocked_count:
                raise UserError(self.env._("This customer asked not to be written to."))
        typed = self._nc_typed()
        missing = [v.label for v in self._nc_free_variables() if not (typed[v.line_type, v.name] or '').strip()]
        if missing:
            raise UserError(self.env._("Write the text of: %s", ', '.join(missing)))
        self._nc_send(self.template_id, list(numbers.items()), typed, self.attachment_ids[:1])
        return {'type': 'ir.actions.act_window_close'}

    @api.model
    def _nc_send(self, template, targets, typed=None, attachment=None, by_queue=False):
        """``targets``: (document, (number, partner, what was written)). Each is written in the document's history,
        then sent. Used by the window and by every automation."""
        self.env['ncollection.whatsapp.account']._nc_check_licence()
        account = template.sudo().account_id
        if template.status != 'approved' or not account.active:
            raise UserError(self.env._("The template %s is not approved.", template.name))
        if account.mode == 'live' and account.state != 'connected':
            raise UserError(self.env._("The WhatsApp account is not connected."))
        if attachment and not attachment.has_access('read'):
            raise AccessError(self.env._("You cannot send this file."))
        queued = self.env['ncollection.whatsapp.message']
        for record, (number, partner, raw) in targets:
            queued |= self._nc_send_one(template, account, record, number, partner, raw, typed, attachment)
        queued._nc_dispatch(by_queue=by_queue or len(queued) > 1)
        return queued

    @api.model
    def _nc_send_one(self, template, account, record, number, partner, raw, typed, attachment):
        values = template._nc_values(record, typed)
        file = template._nc_header_file(record, attachment)
        payload = template._nc_payload(values, file and file[0])
        Message = self.env['ncollection.whatsapp.message']
        channel = record if record._name == 'discuss.channel' else None
        # sudo: anyone who may read the document may write to its customer with an approved template
        target = record.sudo().with_context(mail_post_autofollow=False, mail_create_nosubscribe=True)
        mail = target.message_post(
            body=template._nc_chatter_body(values), message_type='whatsapp_message',
            subtype_xmlid='mail.mt_comment' if channel else 'mail.mt_note',
            author_id=self.env.user.partner_id.id, attachments=[(file[0], file[2])] if file else [],
            **({'nc_wa_template': True} if channel else {}))
        message = Message._nc_queue(
            account, number, payload, mail, template_id=template.id, partner_id=partner.id, raw_number=raw,
            attachment_id=mail.attachment_ids[:1].id if file else False)
        if channel:
            message._nc_tell()
            return message
        self.env['mail.notification'].sudo().create({
            'author_id': mail.author_id.id, 'mail_message_id': mail.id, 'res_partner_id': partner.id,
            'notification_type': 'whatsapp', 'is_read': True, 'nc_wa_message_id': message.id,
            'notification_status': 'ready'})
        if message.state != 'outgoing':
            message._nc_tell()
        self._nc_tell_conversation(account, number, record, mail)
        return message

    @api.model
    def _nc_tell_conversation(self, account, number, record, mail):
        """The people already talking with this customer see what else was sent."""
        channel = self.env['discuss.channel'].sudo().search([
            ('channel_type', '=', 'whatsapp'), ('nc_wa_account_id', '=', account.id),
            ('nc_wa_number', '=', number or '-')], limit=1)
        if channel:
            channel.message_post(message_type='notification', author_id=mail.author_id.id, body=Markup(
                '<div>%s <a href="#" data-oe-model="%s" data-oe-id="%s">%s</a></div>%s') % (
                    self.env._("Sent from"), record._name, record.id, record.display_name, mail.body))

    @api.model
    def _nc_send_automatic(self, template, records, partners=None, attachment=None):
        """From an automation: whoever has no usable number is skipped, nothing is asked. ``partners``: write to these
        people about the document, rather than to its customer."""
        targets = []
        for record in records:
            for partner in partners if partners is not None else [None]:
                number, who, raw = template._nc_number(partner if partner is not None else record)
                if number:
                    targets.append((record, (number, who, raw)))
        if not targets:
            return self.env['ncollection.whatsapp.message']
        return self._nc_send(template, targets, attachment=attachment, by_queue=True)

    @api.model
    def _nc_send_quietly(self, template, records, partners=None, attachment=None):
        """The same, from inside someone's work (a delivery, a reminder, a sale): a WhatsApp problem is logged and
        never stops it."""
        template = template.sudo()
        if not template or template.status != 'approved' or not records:
            return self.env['ncollection.whatsapp.message']
        try:
            with self.env.cr.savepoint():
                return self._nc_send_automatic(template, records, partners, attachment)
        except (UserError, ValueError) as error:
            _logger.warning("whatsapp: the automatic message %s was not sent for %s: %s", template.id, records, error)
            return self.env['ncollection.whatsapp.message']
