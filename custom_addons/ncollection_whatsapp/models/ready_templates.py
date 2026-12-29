# -*- coding: utf-8 -*-
"""Templates that are ready to submit, for the applications this workspace has. Written once as drafts; one the
workspace deleted or changed is never written again."""
import json
import logging

from odoo import api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

PARAM = 'ncollection_whatsapp.ready_templates'
FOOTER = {'en_US': "Write 'stop' to stop receiving messages", 'ar': "اكتب 'توقف' لإيقاف استلام الرسائل"}

# key: (model, name, category, header file, report, body in English, body in Arabic, what fills {{1}}, {{2}}, ...)
#   'user' = the sender's name, 'company' = the company's, 'link' = the customer's page of the document,
#   'text' = typed when sending, else a field
READY = {
    'contact_message': (
        'res.partner', "Message to a Customer", "رسالة لعميل", 'utility', None,
        "Hello {{1}},\n\nThis is {{2}} from {{3}}. {{4}}\n\nYou can answer here at any time.",
        "مرحبًا {{1}}،\n\nمعك {{2}} من {{3}}. {{4}}\n\nيمكنك الرد هنا في أي وقت.",
        ('name', 'user', 'company', 'text')),
    'sale_order': (
        'sale.order', "Quotation or Order", "عرض سعر أو طلب", 'utility', 'sale.action_report_saleorder',
        "Hello {{1}},\n\nHere is *{{2}}* from {{3}}, for a total of *{{4}} {{5}}*.\n\nReply to this message with any "
        "question.",
        "مرحبًا {{1}}،\n\nمرفق المستند *{{2}}* من {{3}} بإجمالي *{{4}} {{5}}*.\n\nيمكنك الرد هنا لأي استفسار.",
        ('partner_id.name', 'name', 'company', 'amount_total', 'currency_id.name')),
    'purchase_order': (
        'purchase.order', "Request to a Supplier", "طلب إلى مورد", 'utility', 'purchase.action_report_purchase_order',
        "Hello {{1}},\n\nPlease find our document *{{2}}* from {{3}}.\n\nReply here to confirm the prices and the "
        "delivery date.",
        "مرحبًا {{1}}،\n\nمرفق المستند *{{2}}* من {{3}}.\n\nيرجى الرد هنا لتأكيد الأسعار وموعد التسليم.",
        ('partner_id.name', 'name', 'company')),
    'delivery': (
        'stock.picking', "Order on Its Way", "الطلب في الطريق", 'utility', None,
        "Hello {{1}},\n\nYour order {{2}} from {{3}} has left our warehouse. Delivery number: *{{4}}*.\n\nThank you "
        "for your trust.",
        "مرحبًا {{1}}،\n\nخرج طلبك {{2}} من مخازن {{3}}. رقم التسليم: *{{4}}*.\n\nشكرًا لثقتك بنا.",
        ('partner_id.name', 'origin', 'company', 'name')),
    'invoice': (
        'account.move', "Invoice", "فاتورة", 'utility', 'account.account_invoices',
        "Hello {{1}},\n\nHere is your invoice *{{2}}* from {{3}}: *{{4}} {{5}}*, due on {{6}}.\n\nSee it online: "
        "{{7}}\n\nThank you.",
        "مرحبًا {{1}}،\n\nمرفق فاتورتك *{{2}}* من {{3}} بقيمة *{{4}} {{5}}* وتستحق في {{6}}.\n\nلعرضها على الإنترنت: "
        "{{7}}\n\nشكرًا لك.",
        ('partner_id.name', 'name', 'company', 'amount_total', 'currency_id.name', 'invoice_date_due', 'link')),
    'payment': (
        'account.payment', "Payment Received", "استلام دفعة", 'utility', 'account.action_report_payment_receipt',
        "Hello {{1}},\n\n{{2}} has received your payment of *{{3}} {{4}}* on {{5}}. The receipt is attached.\n\nThank "
        "you.",
        "مرحبًا {{1}}،\n\nاستلمت {{2}} دفعتك بقيمة *{{3}} {{4}}* بتاريخ {{5}}. الإيصال مرفق.\n\nشكرًا لك.",
        ('partner_id.name', 'company', 'amount', 'currency_id.name', 'date')),
    'lead': (
        'crm.lead', "Follow Up a Request", "متابعة طلب", 'marketing', None,
        "Hello {{1}},\n\nThis is {{2}} from {{3}} about your request \"{{4}}\". When is a good time to talk?",
        "مرحبًا {{1}}،\n\nمعك {{2}} من {{3}} بخصوص طلبك \"{{4}}\". ما الوقت المناسب للتواصل؟",
        ('contact_name', 'user', 'company', 'name')),
    'meeting': (
        'calendar.event', "Meeting Reminder", "تذكير باجتماع", 'utility', None,
        "Hello,\n\nA reminder of your meeting *{{1}}* on {{2}}, with {{3}}.\n\nReply here if you need another time.",
        "مرحبًا،\n\nنذكرك باجتماع *{{1}}* في {{2}} مع {{3}}.\n\nيمكنك الرد هنا إذا احتجت موعدًا آخر.",
        ('name', 'start', 'user_id.name')),
    'event_ticket': (
        'event.registration', "Event Registration", "تأكيد تسجيل فعالية", 'utility', None,
        "Hello {{1}},\n\nYour place at *{{2}}* is confirmed. It starts on {{3}}.\n\nSee you there.",
        "مرحبًا {{1}}،\n\nتم تأكيد تسجيلك في *{{2}}*. تبدأ الفعالية في {{3}}.\n\nنراك هناك.",
        ('name', 'event_id.name', 'event_begin_date')),
    'event_reminder': (
        'event.registration', "Event Reminder", "تذكير بفعالية", 'utility', None,
        "Hello {{1}},\n\n*{{2}}* starts on {{3}}. We look forward to seeing you.",
        "مرحبًا {{1}}،\n\nتبدأ فعالية *{{2}}* في {{3}}. نتطلع إلى رؤيتك.",
        ('name', 'event_id.name', 'event_begin_date')),
    'pos_receipt': (
        'pos.order', "Shop Receipt", "إيصال شراء", 'utility', None,
        "Hello,\n\nThank you for your purchase at {{1}}. Receipt *{{2}}*, total *{{3}} {{4}}*.\n\nWe hope to see you "
        "again soon.",
        "مرحبًا،\n\nشكرًا لشرائك من {{1}}. رقم الإيصال *{{2}}* والإجمالي *{{3}} {{4}}*.\n\nنتمنى رؤيتك قريبًا.",
        ('company', 'name', 'amount_total', 'currency_id.name')),
    'ticket': (
        'helpdesk.ticket', "Support Request Received", "استلام طلب دعم", 'utility', None,
        "Hello {{1}},\n\nWe received your request *{{2}}*: {{3}}.\n\nOur team will answer you as soon as possible.",
        "مرحبًا {{1}}،\n\nاستلمنا طلبك *{{2}}*: {{3}}.\n\nسيرد عليك فريقنا في أقرب وقت.",
        ('partner_id.name', 'number', 'name')),
    'reopen': (
        'discuss.channel', "Reopen a Conversation", "إعادة فتح محادثة", 'marketing', None,
        "Hello {{1}},\n\nWe would like to continue our conversation. Reply to this message whenever it suits you.",
        "مرحبًا {{1}}،\n\nنود متابعة محادثتنا معك. يمكنك الرد على هذه الرسالة في الوقت الذي يناسبك.",
        ('name',)),
}
SAMPLES = {
    'name': "S00042", 'partner_id.name': "Sara Ahmed", 'contact_name': "Sara Ahmed", 'user_id.name': "Omar",
    'currency_id.name': "AED", 'event_id.name': "Open Day", 'amount_total': "1,250.00", 'amount': "1,250.00",
    'amount_total_signed': "1,250.00", 'origin': "S00042", 'number': "HT00042", 'invoice_date_due': "31/12/2026",
    'date': "31/12/2026", 'start': "31/12/2026 10:00", 'event_begin_date': "31/12/2026 10:00",
    'link': "https://example.com/my", 'text': "Your documents are ready.", 'user': "Omar", 'company': "Your Company"}
# what 'name' is, where it is not a document's number
NAMES = {'res.partner': "Sara Ahmed", 'discuss.channel': "Sara Ahmed", 'event.registration': "Sara Ahmed",
         'account.move': "INV/2026/00042", 'purchase.order': "P00042", 'stock.picking': "WH/OUT/00042",
         'crm.lead': "Office furniture", 'calendar.event': "Project meeting",
         'helpdesk.ticket': "Printer does not work", 'pos.order': "Shop/0042"}


class WhatsappTemplateReady(models.Model):
    _inherit = 'ncollection.whatsapp.template'

    def _register_hook(self):
        super()._register_hook()
        self._nc_create_ready()

    @api.model
    def _nc_ready(self):
        """The catalogue; a companion module adds its own."""
        return dict(READY)

    @api.model
    def _nc_create_ready(self):
        """Runs on every registry load, so an application added later brings its templates."""
        params = self.env['ir.config_parameter'].sudo()
        done = set(json.loads(params.get_param(PARAM) or '[]'))
        fresh = {key: row for key, row in self._nc_ready().items() if key not in done and row[0] in self.env}
        if not fresh:
            return
        account = self.env['ncollection.whatsapp.account'].sudo().search([], limit=1)
        for key, (model, name, name_ar, category, report, body, body_ar, values) in fresh.items():
            try:
                with self.env.cr.savepoint():
                    for lang, title, text in (('en_US', name, body), ('ar', name_ar, body_ar)):
                        self._nc_create_one(key, account, model, title, lang, category, report, text, values)
                done.add(key)
            except (UserError, ValueError, KeyError) as error:
                _logger.warning("whatsapp: the ready template %s was not created: %s", key, error)
        params.set_param(PARAM, json.dumps(sorted(done)))

    @api.model
    def _nc_create_one(self, key, account, model, title, lang, category, report, body, values):
        report = report and self.env.ref(report, raise_if_not_found=False)
        template = self.sudo().create({
            'name': title, 'template_name': f'nc_{key}', 'ready_key': key, 'account_id': account.id, 'lang_code': lang,
            'model_id': self.env['ir.model']._get_id(model), 'category': category, 'body': body,
            'footer_text': FOOTER[lang], 'header_type': 'document' if report else 'none',
            'report_id': report and report.id})
        for index, value in enumerate(values, 1):
            row = template.variable_ids.filtered(lambda v, i=index: v.name == str(i))
            sample = (value == 'name' and NAMES.get(model)) or SAMPLES.get(value) or 'Example'
            kind = {'user': 'user_name', 'company': 'company_name', 'link': 'portal_url',
                    'text': 'free_text'}.get(value, 'field')
            row.write({'field_type': kind, 'field_name': value if kind == 'field' else False, 'demo_value': sample})
        return template
