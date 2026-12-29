# -*- coding: utf-8 -*-
from odoo import api, fields, models


class FollowupLevel(models.Model):
    _inherit = 'ncollection.followup.level'

    nc_wa_template_id = fields.Many2one(
        'ncollection.whatsapp.template', string='WhatsApp Template', ondelete='set null',
        domain="[('model', '=', 'res.partner'), ('status', '=', 'approved')]",
        help="Sent together with the e-mail, and alone to a customer who has no e-mail address. The message is kept "
             "in the customer's history, which sales people read too: leave amounts out of it.")


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _nc_can_be_reminded(self, level):
        if super()._nc_can_be_reminded(level):
            return True
        template = level and level.sudo().nc_wa_template_id
        return bool(template and template.status == 'approved' and template._nc_number(self)[0]
                    and self.env['ncollection.whatsapp.account']._nc_licensed())

    def _nc_send_reminder(self, level):
        result = super()._nc_send_reminder(level)
        self.env['ncollection.whatsapp.composer']._nc_send_quietly(level.sudo().nc_wa_template_id, self)
        return result


class WhatsappTemplate(models.Model):
    _inherit = 'ncollection.whatsapp.template'

    @api.model
    def _nc_ready(self):
        return {**super()._nc_ready(), 'payment_reminder': (
            'res.partner', "Payment Reminder", "تذكير بالدفع", 'utility', None,
            "Hello {{1}},\n\nA reminder from {{2}}: some of your invoices are past their due date.\n\nIf you have "
            "already paid, thank you, and please ignore this message. Reply here for a statement or any question.",
            "مرحبًا {{1}}،\n\nتذكير من {{2}}: لديك فواتير تجاوزت تاريخ الاستحقاق.\n\nإذا كنت قد سددتها فشكرًا لك "
            "ويرجى تجاهل هذه الرسالة. يمكنك الرد هنا لطلب كشف حساب أو لأي استفسار.",
            ('name', 'company'))}
