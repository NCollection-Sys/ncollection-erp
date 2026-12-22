# -*- coding: utf-8 -*-
"""REQ-006: quotation / sales order lines carry the invoice line tools, and invoicing never gives a discount twice.
Synthetic data only."""
from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'req006')
class TestReq006SaleOrderPricing(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.customer = cls.env['res.partner'].create({'name': 'REQ006 Synthetic Customer'})
        cls.tax = cls.env['account.tax'].create({'name': 'REQ006 VAT 5', 'amount': 5.0, 'type_tax_use': 'sale'})
        cls.product = cls.env['product.product'].create({
            'name': 'REQ006 Item', 'list_price': 100.0, 'invoice_policy': 'order', 'type': 'consu',
            'taxes_id': [Command.set(cls.tax.ids)]})

    def _order(self, qty=3.0, price=100.0, **line):
        return self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [Command.create(dict({
                'product_id': self.product.id, 'product_uom_qty': qty, 'price_unit': price,
                'tax_ids': [Command.set(self.tax.ids)]}, **line))],
        })

    def _invoice(self, order, qty=None):
        if qty is not None:
            order.order_line.qty_delivered = qty  # not used by an "order" policy; set quantity on the invoice below
        invoice = order._create_invoices()
        if qty is not None:
            invoice.invoice_line_ids.filtered(lambda line: line.display_type == 'product').quantity = qty
        return invoice

    def test_fixed_discount_is_exact_and_follows_price(self):
        order = self._order()
        line = order.order_line
        line.nc_discount_amount = 50.0
        self.assertEqual(line.nc_discount_mode, 'amount')
        self.assertAlmostEqual(line.price_subtotal, 250.0)  # 300 - 50 to the cent
        self.assertAlmostEqual(line.price_total, 262.5)
        line.price_unit = 200.0
        self.assertAlmostEqual(line.nc_discount_amount, 50.0, msg="the money discount stays when the price changes")
        self.assertAlmostEqual(line.price_subtotal, 550.0)
        self.assertTrue(order.nc_has_discount)
        self.assertAlmostEqual(order.nc_total_discount, 50.0)
        self.assertAlmostEqual(order.nc_total_after_discount, 550.0)
        line.discount = 10.0
        self.assertEqual(line.nc_discount_mode, 'percent', "a typed Disc.% is a percentage again")
        self.assertAlmostEqual(line.price_subtotal, 540.0)

    def test_discount_larger_than_line_is_refused(self):
        order = self._order()
        with self.assertRaises(ValidationError):
            order.order_line.nc_discount_amount = 301.0

    def test_typed_amount_and_total_solve_the_price(self):
        order = self._order(qty=4.0)
        line = order.order_line
        line.nc_amount = 1000.0
        self.assertAlmostEqual(line.price_subtotal, 1000.0, places=2)
        line.nc_total_incl = 1050.0
        self.assertAlmostEqual(line.price_total, 1050.0, places=2)
        self.assertEqual(line.product_uom_qty, 4.0, "quantity is never touched")
        # 3 x price cannot be 1000.00 at 2 decimals: the closest booked figure (999.99) is used, never a wrong one
        three = self._order(qty=3.0).order_line
        three.nc_amount = 1000.0
        self.assertAlmostEqual(three.price_subtotal, 999.99, places=2)

    def test_form_onchange_money_discount(self):
        self.env.user.group_ids += self.env.ref('sale.group_discount_per_so_line')
        order = self._order()
        with Form(order) as form:
            with form.order_line.edit(0) as row:
                row.nc_discount_amount = 30.0
        self.assertEqual(order.order_line.nc_discount_mode, 'amount')
        self.assertAlmostEqual(order.order_line.price_subtotal, 270.0)

    def test_full_invoice_carries_the_whole_discount(self):
        order = self._order()
        order.order_line.nc_discount_amount = 50.0
        order.action_confirm()
        invoice = order._create_invoices()
        self.assertAlmostEqual(invoice.amount_untaxed, 250.0)
        self.assertAlmostEqual(invoice.amount_untaxed, order.amount_untaxed)
        self.assertAlmostEqual(invoice.amount_total, order.amount_total)

    def test_partial_invoices_never_give_the_discount_twice(self):
        order = self._order(qty=3.0)
        order.order_line.nc_discount_amount = 100.0  # 300 - 100 = 200 for the whole line
        order.action_confirm()
        first = self._invoice(order, qty=1.0)
        first.action_post()
        second = self._invoice(order, qty=1.0)
        second.action_post()
        third = self._invoice(order)  # the remainder (1)
        third.action_post()
        invoices = first | second | third
        self.assertAlmostEqual(sum(invoices.mapped('amount_untaxed')), 200.0, places=2)
        self.assertAlmostEqual(sum(invoices.mapped('amount_untaxed')), order.amount_untaxed, places=2)
        self.assertEqual(order.order_line.qty_invoiced, 3.0)

    def test_uneven_shares_still_sum_to_the_order_discount(self):
        order = self._order(qty=3.0)
        order.order_line.nc_discount_amount = 100.0  # 33.33 + 33.33 + 33.34
        order.action_confirm()
        totals = []
        for qty in (1.0, 1.0, None):
            invoice = self._invoice(order, qty=qty)
            invoice.action_post()
            totals.append(invoice.amount_untaxed)
        self.assertAlmostEqual(sum(totals), 200.0, places=2)
        self.assertEqual([round(total, 2) for total in totals], [66.67, 66.66, 66.67],
                         'each invoice, not only the sum')

    # ---- the review's scenarios: each document checked, not only the total ----------------------------------------
    def _delivered(self, qty=10.0, price=100.0, discount=100.0):
        self.product.invoice_policy = 'delivery'
        order = self._order(qty=qty, price=price, nc_discount_mode='amount', nc_discount_fixed=discount)
        order.action_confirm()
        return order

    def _next(self, order, delivered, final=False):
        order.order_line.qty_delivered = delivered
        return order._create_invoices(final=final)

    def test_an_edited_draft_quantity_takes_the_share_of_that_quantity(self):
        order = self._delivered()
        first = self._next(order, 4)
        line = first.invoice_line_ids
        self.assertEqual(line.nc_discount_fixed, 40.0)
        line.quantity = 1
        self.assertEqual((line.nc_discount_fixed, line.nc_discount_from_order), (10.0, True))
        first.action_post()
        second = self._next(order, 4)
        self.assertEqual(second.invoice_line_ids.nc_discount_fixed, 30.0)
        third = self._next(order, 8)
        self.assertEqual(third.invoice_line_ids.nc_discount_fixed, 40.0)
        last = self._next(order, 10)
        self.assertEqual(last.invoice_line_ids.nc_discount_fixed, 20.0, 'the last invoice is never blocked')
        self.assertEqual(sum(order.invoice_ids.mapped('amount_untaxed')), 900.0)

    def test_the_invoice_form_keeps_the_share_live(self):
        invoice = self._next(self._delivered(qty=4, price=50.0), 4)
        with Form(invoice) as form:
            with form.invoice_line_ids.edit(0) as row:
                row.quantity = 1
        self.assertEqual(invoice.invoice_line_ids.nc_discount_fixed, 25.0)
        self.assertEqual(invoice.amount_untaxed, 25.0)

    def test_a_discount_typed_on_the_invoice_is_left_alone(self):
        order = self._delivered()
        invoice = self._next(order, 4)
        line = invoice.invoice_line_ids
        line.nc_discount_amount = 5.0
        self.assertFalse(line.nc_discount_from_order)
        line.quantity = 3
        self.assertEqual(line.nc_discount_fixed, 5.0)
        invoice.action_post()
        self.assertEqual(self._next(order, 10).invoice_line_ids.nc_discount_fixed, 95.0, 'the rest of the 100')

    def test_a_tiny_discount_over_many_invoices(self):
        order = self._delivered(price=1.0, discount=0.05)
        shares = []
        for delivered in range(1, 11):
            invoice = self._next(order, delivered)
            shares.append(round(invoice.invoice_line_ids.nc_discount_fixed, 2))
            invoice.action_post()
        self.assertEqual(round(sum(shares), 2), 0.05)
        self.assertTrue(all(0 <= share <= 0.01 for share in shares), shares)

    def test_a_return_is_credited_with_its_own_share(self):
        order = self._delivered(qty=3)
        self._next(order, 3).action_post()
        credit = self._next(order, 2, final=True)
        self.assertEqual(credit.move_type, 'out_refund')
        self.assertEqual(credit.invoice_line_ids.quantity, 1.0)
        self.assertEqual(credit.invoice_line_ids.nc_discount_fixed, 33.33)
        self.assertEqual(credit.amount_untaxed, 66.67)
        credit.action_post()
        self.assertEqual(self._next(order, 3).amount_untaxed, 66.67, 'delivered again: billed again, once')

    def test_a_partial_credit_note(self):
        order = self._delivered(qty=3)
        invoice = self._next(order, 3)
        invoice.action_post()
        credit = invoice._reverse_moves()
        self.assertEqual(credit.invoice_line_ids.nc_discount_fixed, 100.0)
        credit.invoice_line_ids.quantity = 1
        self.assertEqual(credit.amount_untaxed, 66.67)

    def test_reducing_the_order_quantity_cannot_make_a_negative_line(self):
        order = self._order(nc_discount_mode='amount', nc_discount_fixed=250.0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            order.order_line.product_uom_qty = 1
        order.order_line.product_uom_qty = 0   # cancelling a line stays possible
        self.assertEqual(order.amount_untaxed, 0.0)

    def test_the_form_keeps_the_money_discount_when_the_quantity_changes(self):
        """Odoo recomputes Disc.% from the pricelist on a quantity change: not a percentage the user typed."""
        self.env.user.group_ids += self.env.ref('sale.group_discount_per_so_line')
        pricelist = self.env['product.pricelist'].create({'name': 'REQ006', 'item_ids': [Command.create({
            'compute_price': 'percentage', 'percent_price': 10.0, 'applied_on': '3_global'})]})
        order = self._order()
        order.pricelist_id = pricelist
        with Form(order) as form:
            with form.order_line.edit(0) as row:
                row.nc_discount_amount = 50.0
            with form.order_line.edit(0) as row:
                row.product_uom_qty = 4
        line = order.order_line
        self.assertEqual((line.nc_discount_mode, line.nc_discount_fixed), ('amount', 50.0))
        self.assertAlmostEqual(line.price_subtotal, 4 * line.price_unit - 50.0)

    def test_print_settings_follow_the_orders_own_rules(self):
        common = 'base.group_user,sales_team.group_sale_salesman'
        mine = new_test_user(self.env, login='req006_mine', groups=common)
        other = new_test_user(self.env, login='req006_other', groups=common)
        order = self._order()
        order.user_id = mine
        settings = self.env['ncollection.sale.print.setting'].create({'order_id': order.id})
        self.assertTrue(settings.with_user(mine).search([('id', '=', settings.id)]))
        self.assertFalse(settings.with_user(other).search([('id', '=', settings.id)]))

    def test_credit_note_reverses_exactly_its_invoice(self):
        order = self._order()
        order.order_line.nc_discount_amount = 50.0
        order.action_confirm()
        invoice = order._create_invoices()
        invoice.action_post()
        reversal = self.env['account.move.reversal'].with_context(
            active_model='account.move', active_ids=invoice.ids).create({
                'journal_id': invoice.journal_id.id, 'reason': 'REQ006 synthetic'})
        refund = self.env['account.move'].browse(reversal.refund_moves()['res_id'])
        self.assertAlmostEqual(refund.amount_untaxed, invoice.amount_untaxed)
        self.assertEqual(order.order_line.qty_invoiced, 0.0)
        # invoicing again after the refund gives the full discount again (once)
        again = order._create_invoices()
        self.assertAlmostEqual(again.amount_untaxed, 250.0)

    def test_locked_order_is_not_repriced(self):
        order = self._order()
        order.action_confirm()
        order.action_lock()
        with self.assertRaises(UserError):
            order.order_line.nc_discount_amount = 10.0

    def test_sections_and_notes_keep_their_order_on_the_invoice(self):
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id,
            'order_line': [
                Command.create({'display_type': 'line_section', 'name': 'REQ006 Section', 'sequence': 1}),
                Command.create({'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': 10,
                                'sequence': 2, 'nc_discount_amount': 2.0}),
                Command.create({'display_type': 'line_note', 'name': 'REQ006 Note', 'sequence': 3}),
            ],
        })
        order.action_confirm()
        invoice = order._create_invoices()
        kinds = invoice.invoice_line_ids.sorted('sequence').mapped('display_type')
        self.assertEqual(kinds[:3], ['line_section', 'product', 'line_note'])
        self.assertAlmostEqual(invoice.amount_untaxed, 8.0)

    def test_printed_order_shows_discount_summary_and_exact_amount(self):
        order = self._order()
        order.order_line.nc_discount_amount = 50.0
        html = self.env['ir.actions.report']._render_qweb_html(
            'sale.action_report_saleorder', order.ids)[0].decode()
        self.assertIn('nc_total_discount', html)
        self.assertIn('Total After Discount', html)
        self.assertIn('250.00', html)
        plain = self._order()
        html = self.env['ir.actions.report']._render_qweb_html(
            'sale.action_report_saleorder', plain.ids)[0].decode()
        self.assertNotIn('nc_total_discount', html, "no discount, no summary rows")

    def test_custom_print_title_replaces_the_heading(self):
        order = self._order()
        order.write({'nc_print_title_enabled': True, 'nc_print_title': 'عرض سعر REQ006'})
        html = self.env['ir.actions.report']._render_qweb_html(
            'sale.action_report_saleorder', order.ids)[0].decode()
        self.assertIn('عرض سعر REQ006', html)
        self.assertIn(order.name, html)
        with self.assertRaises(ValidationError):
            order.write({'nc_print_title': '<b>x</b>\nsecond line'})
        self.assertFalse(order.copy().nc_print_title_enabled, "a duplicate prints the stock title")
