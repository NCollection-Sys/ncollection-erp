# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.fields import Domain

TEMPLATE = 'ncollection.whatsapp.template'


class EventMail(models.Model):
    _inherit = 'event.mail'

    notification_type = fields.Selection(selection_add=[('whatsapp', 'WhatsApp')])
    template_ref = fields.Reference(ondelete={TEMPLATE: 'cascade'}, selection_add=[(TEMPLATE, 'WhatsApp')])

    def _compute_notification_type(self):
        result = super()._compute_notification_type()
        self.filtered(lambda s: s.template_ref and s.template_ref._name == TEMPLATE).notification_type = 'whatsapp'
        return result

    def _execute_event_based_for_registrations(self, registrations):
        if self.notification_type == 'whatsapp':
            self._nc_send_whatsapp(registrations)
        return super()._execute_event_based_for_registrations(registrations)

    def _nc_send_whatsapp(self, registrations):
        self.env['ncollection.whatsapp.composer']._nc_send_quietly(self.template_ref, registrations)

    def _template_model_by_notification_type(self):
        return {**super()._template_model_by_notification_type(), 'whatsapp': TEMPLATE}


class EventMailRegistration(models.Model):
    _inherit = 'event.mail.registration'

    def _execute_on_registrations(self):
        ours = self.filtered(lambda r: r.scheduler_id.notification_type == 'whatsapp')
        for scheduler, rows in ours.grouped('scheduler_id').items():
            scheduler._nc_send_whatsapp(rows.registration_id)
        ours.mail_sent = True
        return super(EventMailRegistration, self - ours)._execute_on_registrations()


class EventTypeMail(models.Model):
    _inherit = 'event.type.mail'

    notification_type = fields.Selection(selection_add=[('whatsapp', 'WhatsApp')])
    template_ref = fields.Reference(ondelete={TEMPLATE: 'cascade'}, selection_add=[(TEMPLATE, 'WhatsApp')])

    def _compute_notification_type(self):
        result = super()._compute_notification_type()
        self.filtered(lambda s: s.template_ref and s.template_ref._name == TEMPLATE).notification_type = 'whatsapp'
        return result


class WhatsappTemplate(models.Model):
    _inherit = TEMPLATE

    @api.model
    def _search(self, domain, *args, **kwargs):
        """The event's page asks for its own templates through this context key, as it does for e-mails."""
        if self.env.context.get('filter_template_on_event'):
            domain = Domain(domain) & Domain([('model', '=', 'event.registration'), ('status', '=', 'approved')])
        return super()._search(domain, *args, **kwargs)

    def unlink(self):
        references = [f'{template._name},{template.id}' for template in self]
        result = super().unlink()
        for model in ('event.mail', 'event.type.mail'):
            self.env[model].sudo().search([('template_ref', 'in', references)]).unlink()
        return result
