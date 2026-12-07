from odoo import Command
from odoo.tests import tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'nc_invoice_stock')
class TestInvoiceStock(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data['company']
        cls.wh = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.stock_loc = cls.wh.lot_stock_id
        cls.goods = cls.env['product.product'].create({
            'name': 'NC Goods', 'is_storable': True, 'type': 'consu',
            'standard_price': 10.0, 'list_price': 25.0})

    def _onhand(self):
        return self.env['stock.quant']._get_available_quantity(self.goods, self.stock_loc)

    def _doc(self, move_type, qty=5, price=12.0):
        return self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner_a.id,
            'invoice_date': '2026-12-01',
            'invoice_line_ids': [Command.create({
                'product_id': self.goods.id, 'quantity': qty, 'price_unit': price, 'tax_ids': []})],
        })

    def test_off_by_default(self):
        self.assertEqual(self.company.nc_invoice_stock_mode, 'off')
        bill = self._doc('in_invoice')
        bill.action_post()
        self.assertFalse(bill.nc_picking_ids)
        hist = self.env['ncollection.invoice.stock.history'].search([('move_id', '=', bill.id)])
        self.assertEqual(len(hist), 1, 'an off-mode document is reported, never moved')

    def test_prepare_creates_draft_transfer_once(self):
        self.company.nc_invoice_stock_mode = 'prepare'
        bill = self._doc('in_invoice', qty=5)
        bill.action_post()
        self.assertEqual(len(bill.nc_picking_ids), 1)
        picking = bill.nc_picking_ids
        self.assertEqual(picking.picking_type_id, self.wh.in_type_id)
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(self._onhand(), 0, 'prepare never moves stock by itself')
        # reset + re-post: pending transfer cancelled, a new one replaces it; never two live ones
        bill.button_draft()
        self.assertEqual(picking.state, 'cancel')
        bill.action_post()
        live = bill.nc_picking_ids.filtered(lambda p: p.state != 'cancel')
        self.assertEqual(len(live), 1)
        self.assertEqual(sum(live.move_ids.mapped('product_uom_qty')), 5)
        bill._nc_sync_stock()
        self.assertEqual(len(bill.nc_picking_ids.filtered(lambda p: p.state != 'cancel')), 1, 'idempotent')

    def test_immediate_bill_then_invoice(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        bill = self._doc('in_invoice', qty=5, price=12.0)
        bill.action_post()
        self.assertEqual(bill.nc_picking_ids.state, 'done')
        self.assertEqual(self._onhand(), 5)
        receipt_move = bill.nc_picking_ids.move_ids
        self.assertAlmostEqual(receipt_move._get_value_from_account_move(5)['value'], 60.0)
        inv = self._doc('out_invoice', qty=2, price=25.0)
        inv.action_post()
        self.assertEqual(inv.nc_picking_ids.picking_type_id, self.wh.out_type_id)
        self.assertEqual(self._onhand(), 3)
        # credit note returns goods
        refund = self._doc('out_refund', qty=1, price=25.0)
        refund.action_post()
        self.assertEqual(self._onhand(), 4)
        # reset of a moved invoice does not silently reverse stock
        inv.button_draft()
        self.assertEqual(self._onhand(), 4)
        inv.action_post()
        self.assertEqual(self._onhand(), 4, 'already moved quantity is not moved again')

    def test_partial_delivery_then_edit(self):
        self.company.nc_invoice_stock_mode = 'prepare'
        inv = self._doc('out_invoice', qty=4)
        inv.action_post()
        self.assertEqual(sum(inv.nc_picking_ids.move_ids.mapped('product_uom_qty')), 4)
        inv.button_draft()
        inv.invoice_line_ids.quantity = 6
        inv.action_post()
        live = inv.nc_picking_ids.filtered(lambda p: p.state != 'cancel')
        self.assertEqual(sum(live.move_ids.mapped('product_uom_qty')), 6)

    def test_services_and_entries_ignored(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        service = self.env['product.product'].create({'name': 'Svc', 'type': 'service'})
        inv = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.partner_a.id, 'invoice_date': '2026-12-01',
            'invoice_line_ids': [Command.create({'product_id': service.id, 'quantity': 1, 'price_unit': 5})]})
        inv.action_post()
        self.assertFalse(inv.nc_picking_ids)
