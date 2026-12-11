"""Directive four, requirement 3: customer invoices (outgoing) and vendor bills (incoming) are configured
independently; every stock change is a real, validated stock operation; the automation is audited."""
from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'nc_invoice_stock')
class TestStockDirections(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.wh = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.goods = cls.env['product.product'].create({
            'name': 'NC Directional Goods', 'is_storable': True, 'type': 'consu',
            'standard_price': 10.0, 'list_price': 25.0})
        cls.Event = cls.env['ncollection.invoice.stock.event']

    def _onhand(self, product=None):
        return (product or self.goods).with_context(location=self.wh.lot_stock_id.id).qty_available

    def _doc(self, move_type, qty, product=None):
        doc = self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'product_id': (product or self.goods).id, 'quantity': qty,
                                                 'price_unit': 12.0, 'tax_ids': []})]})
        doc.action_post()
        return doc

    def _events(self, doc):
        return self.Event.search([('move_id', '=', doc.id)], order='id')

    # ------------------------------------------------------------------ settings
    def test_defaults_off_and_compatibility_switch(self):
        self.assertEqual((self.company.nc_invoice_stock_out_mode, self.company.nc_invoice_stock_in_mode),
                         ('off', 'off'), 'R04: never on by default')
        self.company.nc_invoice_stock_mode = 'prepare'          # the pre-directive single switch sets both
        self.assertEqual((self.company.nc_invoice_stock_out_mode, self.company.nc_invoice_stock_in_mode),
                         ('prepare', 'prepare'))
        self.company.nc_invoice_stock_in_mode = 'immediate'
        self.assertEqual(self.company.nc_invoice_stock_mode, 'mixed')
        self.assertTrue(self.company.nc_invoice_stock_since, 'switching a direction on stamps the start date')

    def test_directions_are_independent(self):
        self.company.write({'nc_invoice_stock_in_mode': 'immediate', 'nc_invoice_stock_out_mode': 'off'})
        bill = self._doc('in_invoice', 10)
        self.assertEqual(self._onhand(), 10)
        invoice = self._doc('out_invoice', 3)
        self.assertFalse(invoice.nc_picking_ids, 'outgoing is off: the invoice moves nothing')
        self.assertEqual(self._onhand(), 10)
        self.assertEqual(bill.nc_stock_mode, 'immediate')
        self.assertEqual(invoice.nc_stock_mode, 'off')

    # ------------------------------------------------------------------ the four mandatory direct scenarios
    def test_scenario_1_automatic_receipt(self):
        self.company.nc_invoice_stock_in_mode = 'immediate'
        bill = self._doc('in_invoice', 10)
        self.assertEqual(self._onhand(), 10)
        self.assertEqual(len(bill.nc_picking_ids), 1)
        self.assertEqual(bill.nc_picking_ids.state, 'done')
        self.assertEqual(bill.nc_picking_ids.picking_type_code, 'incoming')
        self.assertEqual(self._events(bill).mapped('event'), ['created', 'validated'])
        self.assertTrue(self._events(bill)[-1].automatic)
        self.assertEqual(self._events(bill)[-1].quantity, 10)

    def test_scenario_2_warehouse_receipt(self):
        self.company.nc_invoice_stock_in_mode = 'prepare'
        bill = self._doc('in_invoice', 10)
        self.assertEqual(self._onhand(), 0, 'nothing on hand before the warehouse validates')
        picking = bill.nc_picking_ids
        self.assertNotEqual(picking.state, 'done')
        stock_user = self.env['res.users'].create({
            'name': 'Warehouse Clerk', 'login': 'nc_wh_clerk', 'company_id': self.company.id,
            'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.set([self.env.ref('stock.group_stock_user').id])]})
        picking.with_user(stock_user).button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(self._onhand(), 10)
        validated = self._events(bill).filtered(lambda e: e.event == 'validated')
        self.assertEqual(validated.user_id, stock_user)
        self.assertFalse(validated.automatic)

    def test_scenario_3_automatic_delivery(self):
        self.company.write({'nc_invoice_stock_in_mode': 'immediate', 'nc_invoice_stock_out_mode': 'immediate'})
        self._doc('in_invoice', 10)
        invoice = self._doc('out_invoice', 3)
        self.assertEqual(self._onhand(), 7)
        self.assertEqual(len(invoice.nc_picking_ids), 1)
        self.assertEqual(invoice.nc_picking_ids.state, 'done')
        self.assertEqual(invoice.nc_picking_ids.picking_type_code, 'outgoing')

    def test_scenario_4_warehouse_delivery(self):
        self.company.write({'nc_invoice_stock_in_mode': 'immediate', 'nc_invoice_stock_out_mode': 'prepare'})
        self._doc('in_invoice', 10)
        invoice = self._doc('out_invoice', 3)
        self.assertEqual(self._onhand(), 10, 'unchanged until the delivery is validated')
        invoice.nc_picking_ids.button_validate()
        self.assertEqual(self._onhand(), 7)

    def test_scenario_9_insufficient_stock_never_negative(self):
        self.company.write({'nc_invoice_stock_in_mode': 'immediate', 'nc_invoice_stock_out_mode': 'immediate'})
        self._doc('in_invoice', 2)
        invoice = self._doc('out_invoice', 5)            # policy 'allow' (default): posts, delivery waits
        self.assertEqual(self._onhand(), 2, 'never driven negative, nothing forced')
        self.assertNotEqual(invoice.nc_picking_ids.state, 'done')
        pending = self._events(invoice).filtered(lambda e: e.event == 'pending')
        self.assertEqual(len(pending), 1)
        self.assertIn('Not enough stock', pending.reason)
        # N09 'block' still refuses a short invoice for a user without the advance right
        self.company.nc_invoice_stock_post_policy = 'block'
        accountant = self.env['res.users'].create({
            'name': 'Accountant', 'login': 'nc_dir_acc', 'company_id': self.company.id,
            'company_ids': [Command.set(self.company.ids)],
            'group_ids': [Command.set([self.env.ref('account.group_account_invoice').id])]})
        short = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'product_id': self.goods.id, 'quantity': 50, 'price_unit': 1.0,
                                                 'tax_ids': []})]})
        with self.assertRaises(UserError):
            short.with_user(accountant).action_post()

    def test_scenario_10_no_duplicates_on_retry(self):
        self.company.write({'nc_invoice_stock_in_mode': 'immediate', 'nc_invoice_stock_out_mode': 'prepare'})
        bill = self._doc('in_invoice', 10)
        for _ in range(3):
            bill._nc_sync_stock()
            bill._nc_after_post()
        self.assertEqual(len(bill.nc_picking_ids), 1)
        self.assertEqual(self._onhand(), 10)
        invoice = self._doc('out_invoice', 4)
        invoice.button_draft()
        invoice.action_post()
        invoice._nc_sync_stock()
        live = invoice.nc_picking_ids.filtered(lambda p: p.state != 'cancel')
        self.assertEqual(len(live), 1, 'reset + re-post + retry: one live delivery')
        self.assertEqual(sum(live.move_ids.mapped('product_uom_qty')), 4)
        self.assertIn('cancelled', self._events(invoice).mapped('event'))

    def test_tracked_product_waits_never_invents_lot(self):
        lot_goods = self.env['product.product'].create({
            'name': 'NC Lot Goods', 'is_storable': True, 'type': 'consu', 'tracking': 'lot'})
        self.company.nc_invoice_stock_in_mode = 'immediate'
        bill = self._doc('in_invoice', 5, product=lot_goods)
        self.assertNotEqual(bill.nc_picking_ids.state, 'done')
        self.assertFalse(self.env['stock.lot'].search([('product_id', '=', lot_goods.id)]), 'no lot invented')
        self.assertEqual(self._onhand(lot_goods), 0)
        self.assertIn('Lot / serial', self._events(bill).filtered(lambda e: e.event == 'pending').reason)

    def test_uom_conversion(self):
        dozen = self.env.ref('uom.product_uom_dozen')
        self.company.nc_invoice_stock_in_mode = 'immediate'
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'product_id': self.goods.id, 'quantity': 2, 'price_unit': 100.0,
                                                 'product_uom_id': dozen.id, 'tax_ids': []})]})
        bill.action_post()
        self.assertEqual(self._onhand(), 24, '2 dozen = 24 units')

    # ------------------------------------------------------------------ audit trail integrity
    def test_events_are_append_only(self):
        self.company.nc_invoice_stock_in_mode = 'immediate'
        bill = self._doc('in_invoice', 1)
        event = self._events(bill)[:1]
        with self.assertRaises(UserError):
            event.write({'reason': 'forged'})
        with self.assertRaises(UserError):
            event.unlink()
        with self.assertRaises(UserError):
            self.Event.create({'company_id': self.company.id, 'event': 'created'})

    def test_events_company_isolation(self):
        self.company.nc_invoice_stock_in_mode = 'immediate'
        self._doc('in_invoice', 1)
        other = self.setup_other_company()['company'] if hasattr(self, 'setup_other_company') \
            else self.company_data_2['company']
        outsider = self.env['res.users'].create({
            'name': 'Other company clerk', 'login': 'nc_dir_other', 'company_id': other.id,
            'company_ids': [Command.set(other.ids)],
            'group_ids': [Command.set([self.env.ref('stock.group_stock_user').id])]})
        self.assertFalse(self.Event.with_user(outsider).search([]), 'no event of another company is visible')
