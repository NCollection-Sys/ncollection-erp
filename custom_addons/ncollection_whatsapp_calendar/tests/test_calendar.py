# -*- coding: utf-8 -*-
from odoo.tests import tagged

from odoo.addons.ncollection_whatsapp.tests.common import WhatsappCase


@tagged('post_install', '-at_install')
class TestMeeting(WhatsappCase):

    def test_the_people_are_reminded(self):
        template = self.make_template(model_id=self.env['ir.model']._get_id('calendar.event'), body='Soon: {{1}}')
        alarm = self.env['calendar.alarm'].create({
            'name': 'WhatsApp', 'alarm_type': 'whatsapp', 'interval': 'hours', 'duration': 1,
            'nc_wa_template_id': template.id})
        second = self.env['res.partner'].create({'name': 'Declined', 'phone': '+971507654321'})
        event = self.env['calendar.event'].create({
            'name': 'Visit', 'start': '2030-01-01 10:00:00', 'stop': '2030-01-01 11:00:00',
            'alarm_ids': [(6, 0, alarm.ids)],
            'partner_ids': [(6, 0, (self.customer | second).ids)]})
        event.attendee_ids.filtered(lambda a: a.partner_id == second).state = 'declined'
        self.patch(self.env.registry['calendar.alarm_manager'], '_get_events_by_alarm_to_notify',
                   lambda manager, kind: {alarm.id: event.ids} if kind == 'whatsapp' else {})
        self.env['calendar.alarm_manager']._send_reminder()
        message = self.Message.search([('template_id', '=', template.id)])
        self.assertEqual(message.partner_id, self.customer)
        self.assertIn('Visit', message.payload)
        self.assertIn('whatsapp', event._get_trigger_alarm_types())
