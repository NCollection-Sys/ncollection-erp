# -*- coding: utf-8 -*-
from odoo.tests import tagged

from odoo.addons.ncollection_whatsapp.tests.common import WhatsappCase


@tagged('post_install', '-at_install')
class TestReceipt(WhatsappCase):

    def test_the_button_follows_the_template(self):
        config = self.env['pos.config'].search([], limit=1) or self.env['pos.config'].create({'name': 'Shop'})
        config.nc_wa_template_id = False
        self.assertFalse(config.nc_wa_offered)
        template = self.make_template(model_id=self.env['ir.model']._get_id('pos.order'), body='Receipt {{1}}')
        config.nc_wa_template_id = template
        self.assertTrue(config.nc_wa_offered)
        order = self.env['pos.order'].new({'config_id': config.id, 'name': 'Shop/1'})
        self.assertEqual(self.env['ncollection.whatsapp.composer']._nc_target(template, order, '050 123 4567')[1][2],
                         '050 123 4567')
        template.status = 'paused'
        config.invalidate_recordset(['nc_wa_offered'])
        self.assertFalse(config.nc_wa_offered)
