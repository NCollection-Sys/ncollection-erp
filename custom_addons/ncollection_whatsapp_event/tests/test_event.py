# -*- coding: utf-8 -*-
from odoo.tests import tagged

from odoo.addons.ncollection_whatsapp.tests.common import WhatsappCase


@tagged('post_install', '-at_install')
class TestEvent(WhatsappCase):

    def test_registration_and_choice_of_template(self):
        template = self.make_template(
            model_id=self.env['ir.model']._get_id('event.registration'), body='Welcome {{1}}')
        found = self.env['ncollection.whatsapp.template'].with_context(filter_template_on_event=True).search([])
        self.assertIn(template, found)
        self.assertNotIn(self.template, found)
        event = self.env['event.event'].create({
            'name': 'Open day', 'date_begin': '2030-01-01 10:00:00', 'date_end': '2030-01-01 18:00:00',
            'event_mail_ids': [(5, 0), (0, 0, {
                'interval_unit': 'now', 'interval_type': 'after_sub',
                'template_ref': '%s,%d' % (template._name, template.id)})]})
        self.assertEqual(event.event_mail_ids.notification_type, 'whatsapp')
        registration = self.env['event.registration'].create({
            'event_id': event.id, 'name': 'Sara', 'phone': '+971501234567', 'state': 'open'})
        event.event_mail_ids.execute()
        message = self.Message.search([('template_id', '=', template.id)])
        self.assertEqual((message.mail_message_id.res_id, message.number), (registration.id, self.number))
