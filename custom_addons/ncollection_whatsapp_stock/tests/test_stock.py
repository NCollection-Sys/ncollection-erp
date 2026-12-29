# -*- coding: utf-8 -*-
from odoo.tests import tagged

from odoo.addons.ncollection_whatsapp.tests.common import WhatsappCase


@tagged('post_install', '-at_install')
class TestDelivery(WhatsappCase):

    def deliver(self):
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        product = self.env['product.product'].create({'name': 'Box', 'type': 'consu'})
        picking = self.env['stock.picking'].create({
            'picking_type_id': warehouse.out_type_id.id, 'partner_id': self.customer.id,
            'location_id': warehouse.lot_stock_id.id,
            'location_dest_id': self.env.ref('stock.stock_location_customers').id,
            'move_ids': [(0, 0, {
                'product_id': product.id, 'product_uom_qty': 1, 'location_id': warehouse.lot_stock_id.id,
                'location_dest_id': self.env.ref('stock.stock_location_customers').id})]})
        picking.action_confirm()
        picking.move_ids.quantity = 1
        picking.move_ids.picked = True
        picking.with_context(skip_sms=True).button_validate()
        self.assertEqual(picking.state, 'done')
        return picking

    def test_the_customer_is_told(self):
        template = self.make_template(model_id=self.env['ir.model']._get_id('stock.picking'), body='Sent: {{1}}')
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
        self.deliver()
        self.assertFalse(self.Message.search([('template_id', '=', template.id)]), "nothing until one is chosen")
        warehouse.out_type_id.nc_wa_template_id = template
        picking = self.deliver()
        message = self.Message.search([('template_id', '=', template.id)])
        self.assertEqual(message.mail_message_id.res_id, picking.id)
        self.assertIn(picking.name, message.payload)

    def test_a_problem_does_not_hold_the_goods(self):
        template = self.make_template(model_id=self.env['ir.model']._get_id('stock.picking'), body='Sent: {{1}}')
        self.env['stock.warehouse'].search([]).out_type_id.nc_wa_template_id = template
        self.account.active = False
        with self.assertLogs('odoo.addons.ncollection_whatsapp.wizard.composer', 'WARNING'):
            self.deliver()
