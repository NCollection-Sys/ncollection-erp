# -*- coding: utf-8 -*-
from odoo.tests import tagged

from odoo.addons.ncollection_whatsapp.tests.common import WhatsappCase


@tagged('post_install', '-at_install')
class TestReminder(WhatsappCase):

    def test_a_customer_without_an_email(self):
        template = self.make_template(body='Overdue, {{1}}')
        level = self.env['ncollection.followup.level'].create({
            'name': 'First', 'delay': 3, 'subject': 'Reminder', 'body': '<p>Please pay</p>'})
        self.customer.email = False
        self.assertFalse(self.customer._nc_can_be_reminded(level))
        level.nc_wa_template_id = template
        self.assertTrue(self.customer._nc_can_be_reminded(level))
        self.customer._nc_send_reminder(level)
        message = self.Message.search([('template_id', '=', template.id)])
        self.assertEqual((message.partner_id, message.number), (self.customer, self.number))
        self.assertEqual(self.customer.nc_followup_level_id, level)
        self.customer.phone = False
        self.assertFalse(self.customer._nc_can_be_reminded(level))
