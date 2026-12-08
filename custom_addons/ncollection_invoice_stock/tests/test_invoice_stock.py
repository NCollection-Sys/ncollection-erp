from odoo import Command, fields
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
        return sum(self.env['stock.quant'].search([('product_id', '=', self.goods.id),
                   ('location_id', 'child_of', self.stock_loc.id)]).mapped('quantity'))

    def _doc(self, move_type, qty=5, price=12.0):
        return self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner_a.id,
            'invoice_date': fields.Date.today(),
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
        # a credit note alone is not a physical return (default policy)
        refund = self._doc('out_refund', qty=1, price=25.0)
        refund.action_post()
        self.assertEqual(self._onhand(), 3)
        # reset of a moved invoice does not silently reverse stock
        inv.button_draft()
        self.assertEqual(self._onhand(), 3)
        inv.action_post()
        self.assertEqual(self._onhand(), 3, 'already moved quantity is not moved again')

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
            'move_type': 'out_invoice', 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'product_id': service.id, 'quantity': 1, 'price_unit': 5})]})
        inv.action_post()
        self.assertFalse(inv.nc_picking_ids)


@tagged('post_install', '-at_install', 'nc_invoice_stock')
class TestInvoiceStockValuation(TestInvoiceStock):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        categ = cls.env['product.category'].create({
            'name': 'NC AVCO real time',
            'property_cost_method': 'average',
            'property_valuation': 'real_time',
        })
        cls.goods.categ_id = categ
        cls.goods.standard_price = 10.0
        cls.wh2 = cls.env['stock.warehouse'].create({
            'name': 'NC Second', 'code': 'NC2', 'company_id': cls.company.id})

    def test_bill_price_drives_avco_and_cogs(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        # D2: perpetual (real-time, Anglo-Saxon) valuation, so the COGS assertion below always runs
        self.company.anglo_saxon_accounting = True
        self.goods.categ_id.write({'property_cost_method': 'average', 'property_valuation': 'real_time'})
        self.assertEqual(self.goods.valuation, 'real_time')
        bill = self._doc('in_invoice', qty=4, price=12.0)
        bill.action_post()
        self.assertEqual(bill.nc_picking_ids.state, 'done')
        self.assertAlmostEqual(self.goods.standard_price, 12.0, msg='receipt valued at the bill price (AVCO)')
        inv = self._doc('out_invoice', qty=1, price=30.0)
        inv.action_post()
        cogs = inv.line_ids.filtered(lambda line: line.display_type == 'cogs')
        self.assertTrue(cogs, 'a real-time valued sale books COGS')
        self.assertAlmostEqual(sum(cogs.mapped('debit')), 12.0, msg='COGS = 1 x average cost 12')
        self.assertAlmostEqual(sum(cogs.mapped('debit')), sum(cogs.mapped('credit')))
        # one delivery only, no second movement for the invoice
        self.assertEqual(len(inv.nc_picking_ids), 1)
        self.assertEqual(sum(inv.nc_picking_ids.move_ids.mapped('quantity')), 1)

    def test_second_warehouse(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        bill = self._doc('in_invoice', qty=3)
        bill.nc_stock_warehouse_id = self.wh2
        bill.action_post()
        self.assertEqual(bill.nc_picking_ids.picking_type_id, self.wh2.in_type_id)
        self.assertEqual(self.env['stock.quant']._get_available_quantity(self.goods, self.wh2.lot_stock_id), 3)
        self.assertEqual(self._onhand(), 0, 'main warehouse untouched')

    def test_credit_notes_do_not_move_stock_by_default(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        self._doc('in_invoice', qty=5).action_post()
        refund = self._doc('out_refund', qty=2)
        refund.action_post()
        self.assertFalse(refund.nc_picking_ids, 'a credit note is not a physical return')
        self.assertEqual(self._onhand(), 5)
        self.company.nc_invoice_stock_refund_mode = 'prepare'
        vrefund = self._doc('in_refund', qty=1)
        vrefund.action_post()
        self.assertEqual(vrefund.nc_picking_ids.picking_type_id, self.wh.out_type_id)
        self.assertNotEqual(vrefund.nc_picking_ids.state, 'done', 'a prepared return waits for the warehouse')
        self.assertEqual(self._onhand(), 5)

    def test_cancel_after_delivery_keeps_stock(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        self._doc('in_invoice', qty=5).action_post()
        inv = self._doc('out_invoice', qty=2)
        inv.action_post()
        inv.button_draft()
        inv.button_cancel()
        self.assertEqual(inv.nc_picking_ids.state, 'done')
        self.assertEqual(self._onhand(), 3, 'cancelling the invoice never silently reverses a delivery')

    def test_tracked_product_waits_for_lot(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        self.goods.tracking = 'lot'
        bill = self._doc('in_invoice', qty=2)
        bill.action_post()
        self.assertNotEqual(bill.nc_picking_ids.state, 'done')

    def test_history_lists_only_unmoved(self):
        off = self._doc('in_invoice', qty=1)
        off.action_post()
        self.company.nc_invoice_stock_mode = 'prepare'
        on = self._doc('in_invoice', qty=1)
        on.action_post()
        H = self.env['ncollection.invoice.stock.history']
        H.init()
        self.assertTrue(H.search([('move_id', '=', off.id)]))
        self.assertFalse(H.search([('move_id', '=', on.id)]))

    def test_product_moves_button(self):
        action = self.goods.action_nc_view_stock_moves()
        self.assertEqual(action['res_model'], 'stock.move')
        self.assertIn(('product_id', 'in', self.goods.ids), action['domain'])
        self.assertEqual(action['views'][0][1], 'list', 'the moves open as a list')
        self.assertNotIn('search_default_done', action['context'], 'pending moves are not hidden')


@tagged('post_install', '-at_install', 'nc_invoice_stock')
class TestInvoiceStockBoundaries(TestInvoiceStock):

    def test_accountant_without_stock_rights_can_post(self):
        self.company.nc_invoice_stock_mode = 'prepare'
        accountant = self.env['res.users'].create({
            'name': 'NC Accountant', 'login': 'nc_acc_only', 'company_id': self.company.id,
            'company_ids': [(6, 0, self.company.ids)],
            'group_ids': [(6, 0, [self.env.ref('account.group_account_invoice').id,
                                  self.env.ref('base.group_user').id])]})
        self.assertFalse(accountant.has_group('stock.group_stock_user'))
        bill = self._doc('in_invoice', qty=2).with_user(accountant)
        bill.action_post()
        self.assertEqual(len(bill.sudo().nc_picking_ids), 1)
        bill.button_draft()
        self.assertEqual(bill.sudo().nc_picking_ids.state, 'cancel')

    def test_backorder_keeps_link_value_and_idempotency(self):
        self.company.nc_invoice_stock_mode = 'prepare'
        bill = self._doc('in_invoice', qty=10, price=7.0)
        bill.action_post()
        picking = bill.nc_picking_ids
        picking.move_ids.quantity = 6
        picking.move_ids.picked = True
        picking.with_context(skip_sms=True)._action_done()
        backorder = bill.nc_picking_ids - picking
        self.assertEqual(len(backorder), 1, 'the backorder stays linked to the bill')
        self.assertEqual(backorder.move_ids.nc_invoice_line_id, bill.invoice_line_ids)
        self.assertAlmostEqual(backorder.move_ids._get_value_from_account_move(4)['value'], 28.0)
        bill._nc_sync_stock()
        self.assertEqual(len(bill.nc_picking_ids), 2, 'no duplicate for the open backorder')
        bill.button_draft()
        self.assertEqual(backorder.state, 'cancel')
        bill.action_post()
        live = bill.nc_picking_ids.filtered(lambda p: p.state not in ('cancel',))
        self.assertAlmostEqual(sum(m.product_uom_qty for m in live.move_ids if m.state != 'done') + 6, 10)

    def test_duplicate_flag_and_skip(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        bill = self._doc('in_invoice', qty=1)
        bill.nc_stock_skip = True
        bill.action_post()
        self.assertFalse(bill.nc_picking_ids)

    def test_history_is_company_scoped(self):
        """Review HIGH 1: the history SQL view gets its own company rule (the line rules do not reach a view)."""
        from odoo.tests import new_test_user
        other = self.setup_other_company()['company']
        self._doc('in_invoice').action_post()
        foreign = self.env['account.move'].sudo().with_company(other).create({
            'move_type': 'in_invoice', 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({
                'product_id': self.goods.id, 'quantity': 1, 'price_unit': 3.0, 'tax_ids': []})]})
        foreign.action_post()
        self.assertEqual(foreign.company_id, other)
        self.env['ncollection.invoice.stock.history'].flush_model()
        user = new_test_user(self.env, login='nc_hist_ro', groups='base.group_user,account.group_account_readonly',
                             company_id=self.company.id, company_ids=[(6, 0, self.company.ids)])
        rows = self.env['ncollection.invoice.stock.history'].with_user(user).search([])
        self.assertTrue(rows)
        self.assertEqual(rows.company_id, self.company)

    def test_other_posting_paths_follow(self):
        """The engine's _post() is not overridden: the "Post entries" wizard and the auto-post cron still get one
        transfer per document (engine boundary, FPA §6)."""
        self.company.nc_invoice_stock_mode = 'prepare'
        bill = self._doc('in_invoice', qty=2)
        self.env['validate.account.move'].with_context(
            active_model='account.move', active_ids=bill.ids).create({}).validate_move()
        self.assertEqual(bill.state, 'posted')
        self.assertEqual(len(bill.nc_picking_ids), 1)
        auto = self._doc('in_invoice', qty=3)
        auto.write({'auto_post': 'at_date', 'date': fields.Date.today(), 'invoice_date': fields.Date.today()})
        from unittest.mock import patch
        Cron = type(self.env['ir.cron'])
        with patch.object(Cron, '_commit_progress', return_value=1.0):    # the cron commits; a test may not
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual(auto.state, 'posted')
        self.assertEqual(len(auto.nc_picking_ids), 1)

    def test_review_never_retroactive(self):
        """Review M1: a document dated before the mode was switched on never moves stock, even re-posted."""
        old = self._doc('in_invoice', qty=3)
        old.write({'invoice_date': '2025-06-30', 'date': '2025-06-30'})
        self.company.nc_invoice_stock_mode = 'prepare'
        self.assertEqual(self.company.nc_invoice_stock_since, fields.Date.context_today(self.company))
        old.action_post()
        self.assertFalse(old.nc_picking_ids, 'an old document is reported in the history, never moved')
        new = self._doc('in_invoice', qty=3)
        new.action_post()
        self.assertEqual(len(new.nc_picking_ids), 1)

    def test_review_immediate_never_negative(self):
        """Review M3: immediate mode never validates a delivery the stock cannot cover."""
        self.company.nc_invoice_stock_mode = 'immediate'
        inv = self._doc('out_invoice', qty=7)
        inv.action_post()
        self.assertEqual(len(inv.nc_picking_ids), 1)
        self.assertNotEqual(inv.nc_picking_ids.state, 'done')
        self.assertGreaterEqual(self._onhand(), 0)

    def test_immediate_partial_stock_never_negative(self):
        """D2 (post-release a545af4a): a PARTLY available delivery is 'assigned' as well; it was forced to the full
        quantity and drove stock negative. It now waits for the warehouse, stock untouched."""
        self.company.nc_invoice_stock_mode = 'immediate'
        self._doc('in_invoice', qty=3).action_post()
        self.assertEqual(self._onhand(), 3)
        inv = self._doc('out_invoice', qty=7)
        inv.action_post()
        picking = inv.nc_picking_ids
        self.assertEqual(len(picking), 1)
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(self._onhand(), 3, 'nothing delivered automatically from a short stock')
        self.assertIn('not enough stock', ' '.join(inv.message_ids.mapped('body')))

    def test_review_cron_one_failure_does_not_stop_the_rest(self):
        """Review M2: in the auto-post cron a stock problem is reported on the document, the others continue."""
        from unittest.mock import patch
        self.company.nc_invoice_stock_mode = 'prepare'
        a, b = self._doc('in_invoice', qty=1), self._doc('in_invoice', qty=2)
        (a | b).write({'auto_post': 'at_date', 'date': fields.Date.today()})
        Move = type(self.env['account.move'])
        real = Move._nc_sync_stock

        def flaky(recs):
            if a in recs:
                from odoo.exceptions import UserError
                raise UserError(recs.env._('no warehouse'))
            return real(recs)
        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=1.0), \
                patch.object(Move, '_nc_sync_stock', flaky):
            self.env['account.move']._autopost_draft_entries()
        self.assertEqual((a.state, b.state), ('posted', 'posted'))
        self.assertFalse(a.nc_picking_ids)
        self.assertEqual(len(b.nc_picking_ids), 1)
        self.assertIn('no warehouse', a.message_ids[:1].body)


@tagged('post_install', '-at_install', 'nc_invoice_stock')
class TestInvoiceStockPartialAcceptance(TestInvoiceStockValuation):
    """D2 acceptance (post-release a545af4a): Immediate mode with partly available stock, several lines, a second
    warehouse, tracked products and Prepare mode."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.goods2 = cls.env['product.product'].create({
            'name': 'NC Goods 2', 'is_storable': True, 'type': 'consu', 'categ_id': cls.goods.categ_id.id,
            'standard_price': 5.0, 'list_price': 9.0})
        cls.company.anglo_saxon_accounting = True

    def _qty(self, product, location=None):
        return sum(self.env['stock.quant'].search([
            ('product_id', '=', product.id),
            ('location_id', 'child_of', (location or self.stock_loc).id)]).mapped('quantity'))

    def _lines_doc(self, move_type, lines, warehouse=None):
        doc = self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'product_id': p.id, 'quantity': q, 'price_unit': pr, 'tax_ids': []})
                                 for p, q, pr in lines]})
        if warehouse:
            doc.nc_stock_warehouse_id = warehouse
        return doc

    def test_multi_line_one_short_line_holds_the_whole_delivery(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        self._lines_doc('in_invoice', [(self.goods, 3, 12.0), (self.goods2, 10, 5.0)]).action_post()
        self.assertEqual((self._qty(self.goods), self._qty(self.goods2)), (3, 10))
        inv = self._lines_doc('out_invoice', [(self.goods, 5, 30.0), (self.goods2, 2, 9.0)])
        inv.action_post()
        picking = inv.nc_picking_ids
        self.assertEqual(len(picking), 1, 'one pending warehouse operation')
        self.assertEqual(len(picking.move_ids), 2)
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual((self._qty(self.goods), self._qty(self.goods2)), (3, 10), 'nothing delivered, never negative')
        self.assertIn('not enough stock', ' '.join(inv.message_ids.mapped('body')))
        # idempotent: a second sync never adds a transfer or a move
        inv._nc_sync_stock()
        self.assertEqual(len(inv.nc_picking_ids.filtered(lambda p: p.state != 'cancel')), 1)
        self.assertEqual(len(inv.nc_picking_ids.move_ids), 2)
        # COGS of the invoice is the average cost, whatever the delivery timing
        cogs = inv.line_ids.filtered(lambda line: line.display_type == 'cogs')
        self.assertAlmostEqual(sum(cogs.mapped('debit')), 5 * 12.0 + 2 * 5.0)
        self.assertAlmostEqual(sum(cogs.mapped('debit')), sum(cogs.mapped('credit')))
        # the goods arrive; the warehouse validates the pending delivery itself
        self._lines_doc('in_invoice', [(self.goods, 2, 12.0)]).action_post()
        picking.action_assign()
        self.assertEqual(picking.state, 'assigned')
        picking.move_ids.picked = True
        picking.button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual((self._qty(self.goods), self._qty(self.goods2)), (0, 8))

    def test_second_warehouse_partial(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        self._lines_doc('in_invoice', [(self.goods, 1, 12.0)], warehouse=self.wh2).action_post()
        self.assertEqual(self._qty(self.goods, self.wh2.lot_stock_id), 1)
        inv = self._lines_doc('out_invoice', [(self.goods, 2, 30.0)], warehouse=self.wh2)
        inv.action_post()
        self.assertEqual(inv.nc_picking_ids.picking_type_id, self.wh2.out_type_id)
        self.assertNotEqual(inv.nc_picking_ids.state, 'done')
        self.assertEqual(self._qty(self.goods, self.wh2.lot_stock_id), 1)

    def test_full_stock_still_validates_once(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        self._lines_doc('in_invoice', [(self.goods, 4, 12.0), (self.goods2, 4, 5.0)]).action_post()
        inv = self._lines_doc('out_invoice', [(self.goods, 4, 30.0), (self.goods2, 1, 9.0)])
        inv.action_post()
        self.assertEqual(inv.nc_picking_ids.state, 'done')
        self.assertEqual((self._qty(self.goods), self._qty(self.goods2)), (0, 3))
        inv._nc_sync_stock()
        self.assertEqual(len(inv.nc_picking_ids), 1, 'no second movement')

    def test_tracked_outgoing_waits(self):
        self.company.nc_invoice_stock_mode = 'immediate'
        self.goods2.tracking = 'lot'
        inv = self._lines_doc('out_invoice', [(self.goods2, 2, 9.0)])
        inv.action_post()
        self.assertNotEqual(inv.nc_picking_ids.state, 'done')
        self.assertEqual(self._qty(self.goods2), 0)

    def test_prepare_mode_partial_is_unchanged(self):
        self.company.nc_invoice_stock_mode = 'prepare'
        bill = self._lines_doc('in_invoice', [(self.goods, 3, 12.0)])
        bill.action_post()
        self.assertNotEqual(bill.nc_picking_ids.state, 'done', 'prepare never validates')
        inv = self._lines_doc('out_invoice', [(self.goods, 5, 30.0)])
        inv.action_post()
        self.assertEqual(len(inv.nc_picking_ids), 1)
        self.assertNotIn(inv.nc_picking_ids.state, ('done', 'cancel'))
        self.assertEqual(self._qty(self.goods), 0, 'prepare moves no stock')


@tagged('post_install', '-at_install', 'nc_invoice_stock')
class TestInvoiceStockBusinessFlow(TestInvoiceStockValuation):
    """N09 (corrective release): the business flow the tenant runs with direct invoices and bills."""

    def _validate(self, picking):
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=True).button_validate()
        self.assertEqual(picking.state, 'done')

    def test_buy_10_sell_3_return_2_gives_9(self):
        self.company.write({'nc_invoice_stock_mode': 'prepare', 'nc_invoice_stock_refund_mode': 'prepare'})
        self.company.anglo_saxon_accounting = True
        product = self.goods
        self.assertEqual(product.qty_available, 0)
        bill = self._doc('in_invoice', qty=10, price=12.0)
        bill.action_post()
        self.assertEqual(bill.nc_stock_status, 'awaiting_receipt')
        self.assertEqual(product.with_context(warehouse_id=self.wh.id).virtual_available, 10, 'forecast, not on hand')
        self.assertEqual(product.qty_available, 0, 'nothing is on hand before the receipt is validated')
        self._validate(bill.nc_picking_ids)
        bill.invalidate_recordset(['nc_stock_status'])
        self.assertEqual(bill.nc_stock_status, 'done')
        product.invalidate_recordset()
        self.assertEqual(product.qty_available, 10)
        self.assertAlmostEqual(product.standard_price, 12.0)
        inv = self._doc('out_invoice', qty=3, price=30.0)
        inv.action_post()
        self.assertEqual(inv.nc_stock_status, 'awaiting_delivery')
        cogs = inv.line_ids.filtered(lambda line: line.display_type == 'cogs')
        self.assertAlmostEqual(sum(cogs.mapped('debit')), 36.0, msg='COGS 3 x 12, booked once')
        self._validate(inv.nc_picking_ids)
        product.invalidate_recordset()
        self.assertEqual(product.qty_available, 7)
        refund = self._doc('out_refund', qty=2, price=30.0)
        refund.action_post()
        self.assertEqual(refund.nc_stock_status, 'return_required')
        self.assertEqual(refund.nc_picking_ids.picking_type_id, self.wh.in_type_id, 'goods come back in')
        self._validate(refund.nc_picking_ids)
        product.invalidate_recordset()
        self.assertEqual(product.qty_available, 9)
        # one movement per document, never twice
        for doc in (bill, inv, refund):
            doc._nc_sync_stock()
            self.assertEqual(len(doc.nc_picking_ids.filtered(lambda p: p.state != 'cancel')), 1)
        # every quantity is a real stock move (product Stock Moves report)
        moves = self.env['stock.move'].search([('product_id', '=', product.id), ('state', '=', 'done')])
        self.assertEqual(sorted(moves.mapped('product_uom_qty')), [2, 3, 10])

    def test_partial_delivery_status(self):
        self.company.nc_invoice_stock_mode = 'prepare'
        self._doc('in_invoice', qty=2).action_post()
        self._validate(self.env['account.move'].search([('move_type', '=', 'in_invoice')], order='id desc',
                                                       limit=1).nc_picking_ids)
        inv = self._doc('out_invoice', qty=5)
        inv.action_post()
        inv.nc_picking_ids.action_assign()
        inv.invalidate_recordset(['nc_stock_status'])
        self.assertEqual(inv.nc_stock_status, 'partially_available')

    def test_settings_page_offers_the_switch(self):
        """N09: the switch is on the tenant Settings page (Inventory), current company only - it used to be reachable
        only on a tab of the company form."""
        rows = self.env['ncollection.business.settings']._nc_app_settings()
        self.assertIn('nc_invoice_stock_mode', rows)
        self.assertIn('nc_invoice_stock_refund_mode', rows)
        self.assertEqual(rows['nc_invoice_stock_mode'][1], 'inventory')
        settings = self.env['res.config.settings'].create({})
        self.assertEqual(settings.nc_invoice_stock_mode, self.company.nc_invoice_stock_mode)


@tagged('post_install', '-at_install', 'nc_invoice_stock')
class TestInvoiceStockOwnerSettings(TestInvoiceStock):
    """N09: the tenant Owner switches the mode from tenant Settings and the save WORKS (it was refused: the 'since'
    stamp was written as the caller, outside the Workspace Administrator delegation)."""

    def test_owner_switches_mode_from_settings(self):
        if not self.env.ref('ncollection_core.group_role_owner', raise_if_not_found=False):
            self.skipTest('ncollection_core is not installed')
        from odoo.tests import new_test_user  # noqa: PLC0415
        owner = new_test_user(self.env, login='n09_owner', groups='base.group_user,ncollection_core.group_role_owner',
                              company_id=self.company.id, company_ids=[(6, 0, self.company.ids)])
        self.assertFalse(owner.has_group('base.group_erp_manager'), 'the Owner is not a company administrator')
        page = self.env['ncollection.business.settings'].with_user(owner).with_company(self.company).create(
            {'nc_invoice_stock_mode': 'immediate'})
        page.execute()
        self.assertEqual(self.company.nc_invoice_stock_mode, 'immediate')
        self.assertEqual(self.company.nc_invoice_stock_since, fields.Date.context_today(self.company))
        # the stamp itself stays out of the Owner's direct reach
        with self.assertRaises(Exception):
            self.company.with_user(owner).write({'nc_invoice_stock_since': '2020-01-01'})
