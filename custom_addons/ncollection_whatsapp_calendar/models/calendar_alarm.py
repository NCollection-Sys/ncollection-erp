# -*- coding: utf-8 -*-
from odoo import api, fields, models


class CalendarAlarm(models.Model):
    _inherit = 'calendar.alarm'

    alarm_type = fields.Selection(selection_add=[('whatsapp', 'WhatsApp')], ondelete={'whatsapp': 'set default'})
    nc_wa_template_id = fields.Many2one(
        'ncollection.whatsapp.template', string='WhatsApp Template', ondelete='restrict',
        domain="[('model', '=', 'calendar.event'), ('status', '=', 'approved')]")


class CalendarAlarmManager(models.AbstractModel):
    _inherit = 'calendar.alarm_manager'

    @api.model
    def _send_reminder(self):
        result = super()._send_reminder()
        events_by_alarm = self._get_events_by_alarm_to_notify('whatsapp')
        for alarm_id, event_ids in events_by_alarm.items():
            alarm = self.env['calendar.alarm'].browse(alarm_id)
            events = self.env['calendar.event'].browse(event_ids)
            for event in events:
                declined = event.attendee_ids.filtered(lambda a: a.state == 'declined').partner_id
                people = event.partner_ids - declined
                if not alarm.notify_responsible:
                    people -= event.user_id.partner_id
                self.env['ncollection.whatsapp.composer']._nc_send_quietly(alarm.nc_wa_template_id, event, people)
            events._setup_event_recurrent_alarms(events_by_alarm)
        return result


class CalendarEvent(models.Model):
    _inherit = 'calendar.event'

    def _get_trigger_alarm_types(self):
        return super()._get_trigger_alarm_types() + ['whatsapp']
