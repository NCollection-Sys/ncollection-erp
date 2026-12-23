# -*- coding: utf-8 -*-
"""REQ-006 F.2 on RFQs / purchase orders and full / partial vendor bills. Synthetic data only."""
from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'req006', 'nc_order_charges')
class TestPurchaseCharges(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.Type = cls.env['ncollection.invoice.adjustment.type']
        cls.Type.search([]).auto_add = False
        cls.expense = cls.env['account.account'].create({
            'name': 'Synthetic Freight Cost', 'code': 'NCFRT2', 'account_type': 'expense'})
        cls.tax5 = cls.env['account.tax'].create({'name': 'PCH VAT 5', 'amount': 5.0, 'type_tax_use': 'purchase'})
        cls.tax0 = cls.env['account.tax'].create({'name': 'PCH VAT 0', 'amount': 0.0, 'type_tax_use': 'purchase'})
        cls.vendor = cls.env['res.partner'].create({'name': 'Synthetic Supplier'})
        cls.ordered = cls._product('Synthetic Ordered', 'purchase')
        cls.received = cls._product('Synthetic Received', 'receive')

    @classmethod
    def _product(cls, name, method):
        return cls.env['product.product'].create({
            'name': name, 'type': 'service', 'purchase_method': method,
            'supplier_taxes_id': [Command.set(cls.tax5.ids)]})

    def _type(self, name='Freight', **vals):
        return self.Type.create(dict({
            'name': name, 'kind': 'charge', 'value_mode': 'fixed', 'tax_mode': 'lines', 'applies_to': 'both',
            'account_id': self.expense.id, 'company_id': self.company.id}, **vals))

    def _order(self, lines=None):
        lines = lines or [(self.ordered, 3.0, 100.0, self.tax5)]
        return self.env['purchase.order'].create({'partner_id': self.vendor.id, 'order_line': [
            Command.create({'product_id': product.id, 'product_qty': qty, 'price_unit': price,
                            'tax_ids': [Command.set(tax.ids)]}) for product, qty, price, tax in lines]})

    def _charge(self, order, type_=None):
        lines = order.order_line.filtered('nc_charge_type_id')
        return lines.filtered(lambda line: line.nc_charge_type_id == type_) if type_ else lines

    def _booked(self, bills, type_):
        lines = bills.invoice_line_ids.filtered(lambda line: line.nc_order_charge_type_id == type_)
        return round(sum(line.price_subtotal * (-1 if line.move_id.move_type == 'in_refund' else 1)
                         for line in lines), 2)

    def _bill(self, order, received=None):
        if received is not None:
            order.order_line.filtered(lambda line: line.product_id == self.received).qty_received = received
        before = order.invoice_ids
        order.action_create_invoice()
        bill = order.invoice_ids - before
        bill.invoice_date = '2026-01-15'
        return bill

    def test_rfq_charges_and_totals(self):
        freight = self._type(sequence=2)
        discount = self._type('Disc', kind='discount', value_mode='percent', sequence=1)
        order = self._order([(self.ordered, 3.0, 100.0, self.tax5), (self.ordered, 1.0, 100.0, self.tax0)])
        order._nc_set_charges({freight: 10.0, discount: 10.0})
        self.assertEqual({line.tax_ids: line.price_subtotal for line in self._charge(order, freight)},
                         {self.tax5: 7.5, self.tax0: 2.5})
        self.assertAlmostEqual(order.amount_untaxed, 370.0)
        self.assertAlmostEqual(order.nc_total_discount, 40.0)
        self.assertAlmostEqual(order.nc_total_after_discount, 360.0)
        order.order_line[0].product_qty = 7.0
        self.assertAlmostEqual(sum(self._charge(order, discount).mapped('price_subtotal')), -80.0)
        with Form(order) as form:
            with form.order_line.edit(0) as row:
                row.product_qty = 3.0
        self.assertAlmostEqual(order.amount_untaxed, 370.0)

    def test_guards(self):
        freight, customer_only = self._type(), self._type('Customer only', applies_to='customer')
        order = self._order()
        order._nc_set_charges({freight: 50.0})
        line = self._charge(order)
        with self.assertRaises(UserError):
            line.price_unit = 999.0
        with self.assertRaises(ValidationError), self.cr.savepoint():
            line.product_qty = 2.0
        with self.assertRaises(ValidationError), self.cr.savepoint():
            order._nc_set_charges({customer_only: 1.0})
        buyer = new_test_user(self.env, 'chg_buyer', groups='purchase.group_purchase_user')
        order.with_user(buyer)._nc_set_charges({freight.with_user(buyer): 60.0})
        self.assertAlmostEqual(order.amount_untaxed, 360.0)

    def test_full_bill(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        order.button_confirm()
        bill = self._bill(order)
        self.assertAlmostEqual(bill.amount_untaxed, 350.0)
        self.assertAlmostEqual(bill.amount_total, order.amount_total)
        line = bill.invoice_line_ids.filtered('nc_order_charge_type_id')
        self.assertEqual(line.account_id, self.expense)
        bill.action_post()
        self.assertEqual(order.invoice_status, 'invoiced')

    def test_whole_charge_on_the_first_bill_only(self):
        freight = self._type()
        order = self._order([(self.received, 3.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 50.0})
        order.button_confirm()
        self.assertEqual(self._charge(order).qty_to_invoice, 0.0)
        self.assertEqual(order.invoice_status, 'no')
        first = self._bill(order, 1.0)
        second = self._bill(order, 3.0)
        self.assertAlmostEqual(first.amount_untaxed, 150.0)
        self.assertAlmostEqual(second.amount_untaxed, 200.0)
        self.assertEqual(self._booked(first | second, freight), 50.0)

    def test_proportional_parts_add_up_to_the_cent(self):
        freight = self._type(order_invoicing='prorata', sequence=2)
        discount = self._type('Disc', kind='discount', sequence=1)
        for amount, given in ((100.0, 10.0), (99.99, 33.37), (1234.56, 100.01)):
            order = self._order([(self.received, 7.0, 100.0, self.tax5)])
            order._nc_set_charges({freight: amount, discount: given})
            order.button_confirm()
            bills = self.env['account.move']
            for received in (1.0, 3.0, 4.0, 7.0):
                bill = self._bill(order, received)
                bill.action_post()
                bills |= bill
                self.assertLessEqual(self._booked(bills, freight), amount + 0.001)
            self.assertEqual(self._booked(bills, freight), amount)
            self.assertEqual(self._booked(bills, discount), -given)
            self.assertAlmostEqual(sum(bills.mapped('amount_untaxed')), order.amount_untaxed)
            self.assertEqual(order.invoice_status, 'invoiced')

    def test_lowered_part_remains_and_over_billing_is_refused(self):
        freight = self._type()
        order = self._order([(self.received, 2.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 100.0})
        order.button_confirm()
        first = self._bill(order, 1.0)
        first.invoice_line_ids.filtered('nc_order_charge_type_id').quantity = 0.4
        second = self._bill(order, 2.0)
        self.assertEqual(self._booked(second, freight), 60.0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            second.invoice_line_ids.filtered('nc_order_charge_type_id').quantity = 0.7

    def test_credit_note_and_copy_after_the_charge_is_billed_again(self):
        freight = self._type()
        order = self._order()
        order._nc_set_charges({freight: 100.0})
        order.button_confirm()
        first = self._bill(order)
        first.action_post()
        refund = first._reverse_moves([{'invoice_date': first.invoice_date}])
        second = self._bill(order)
        self.assertEqual(self._booked(first | refund | second, freight), 100.0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            refund.button_cancel()
        with self.assertRaises(ValidationError), self.cr.savepoint():
            refund.unlink()
        second.invoice_line_ids.filtered('nc_order_charge_type_id').quantity = 0.4
        third = self._bill(order)                               # the part left, after all products
        self.assertEqual(self._booked(first | refund | second | third, freight), 100.0)
        third.unlink()
        self._charge(order).product_qty = 0.4
        self.assertEqual(self._charge(order.copy()).price_subtotal, 100.0)

    def test_supplier_may_bill_another_price(self):
        """The vendor's own figure is what is booked; it is not turned back into the ordered one."""
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        order.button_confirm()
        bill = self._bill(order)
        bill.invoice_line_ids.filtered('nc_order_charge_type_id').price_unit = 55.0
        bill.action_post()
        self.assertEqual(self._booked(bill, freight), 55.0)
        self.assertEqual(order.invoice_status, 'invoiced')

    def test_returned_goods_credit_the_proportional_discount(self):
        discount = self._type('Disc', kind='discount')
        order = self._order([(self.received, 4.0, 100.0, self.tax5)])
        order._nc_set_charges({discount: 40.0})
        order.button_confirm()
        bill = self._bill(order, 4.0)
        bill.action_post()
        refund = self._bill(order, 3.0)
        self.assertEqual(refund.move_type, 'in_refund')
        self.assertAlmostEqual(refund.amount_untaxed, 90.0)
        self.assertEqual(self._booked(bill | refund, discount), -30.0)

    def test_foreign_currency(self):
        foreign = self.env['res.currency'].with_context(active_test=False).search(
            [('id', '!=', self.company.currency_id.id)], limit=1)
        foreign.active = True
        freight = self._type(order_invoicing='prorata')
        order = self._order([(self.received, 3.0, 100.0, self.tax5)])
        order.currency_id = foreign
        order._nc_set_charges({freight: 100.0})
        order.button_confirm()
        bills = self._bill(order, 1.0) | self._bill(order, 3.0)
        self.assertEqual(bills.currency_id, foreign)
        self.assertEqual(self._booked(bills, freight), 100.0)

    def test_merging_rfqs_adds_the_amounts(self):
        freight = self._type(sequence=1)
        service = self._type('Service', value_mode='percent', sequence=2)
        orders = self._order() | self._order([(self.ordered, 1.0, 100.0, self.tax0)])
        orders[0].date_order = '2026-01-01'
        for order in orders:
            order._nc_set_charges({freight: 50.0, service: 10.0})
        orders.action_merge()
        kept = orders.filtered(lambda order: order.state != 'cancel')
        self.assertEqual(len(kept), 1)
        self.assertTrue(all(line.product_qty == 1.0 for line in self._charge(kept)))
        self.assertAlmostEqual(sum(self._charge(kept, freight).mapped('price_subtotal')), 100.0)
        goods = sum((kept.order_line - self._charge(kept)).mapped('price_subtotal'))
        self.assertAlmostEqual(sum(self._charge(kept, service).mapped('price_subtotal')), goods * 0.1)

    def test_printing(self):
        freight = self._type('Freight Synthetic')
        order = self._order()
        order.write({'order_line': [Command.create({'display_type': 'line_section', 'name': 'Goods', 'sequence': 1,
                                                    'product_qty': 0})]})
        order._nc_set_charges({freight: 51.23})
        report = self.env['ir.actions.report']
        rfq = report._render_qweb_html('purchase.report_purchasequotation', order.ids)[0].decode()
        self.assertEqual(rfq.count('Freight Synthetic'), 1)
        self.assertNotIn('51.23', rfq, "an RFQ asks for prices, it prints none")
        order.button_confirm()
        printed = report._render_qweb_html('purchase.report_purchaseorder', order.ids)[0].decode()
        self.assertEqual(printed.count('Freight Synthetic'), 1)
        self.assertEqual(printed.count('>51.23<'), 1)
        portal = str(self.env['ir.qweb']._render('purchase.purchase_order_portal_content', {
            'order': order, 'report_type': 'html', 'update_dates': False}))
        self.assertEqual(portal.count('Freight Synthetic'), 1)

    # ------------------------------------------------------------------ found by the independent review
    def test_ordering_more_never_bills_without_goods(self):
        discount = self._type('Disc', kind='discount')
        order = self._order([(self.received, 4.0, 100.0, self.tax5)])
        order._nc_set_charges({discount: 40.0})
        order.button_confirm()
        self._bill(order, 2.0)
        order.order_line.filtered(lambda line: line.product_id == self.received).product_qty = 8.0
        self.assertEqual(self._charge(order).qty_to_invoice, 0.0)
        self._bill(order, 8.0)
        self.assertEqual(self._booked(order.invoice_ids, discount), -40.0)

    def test_unsaved_bill_with_fewer_products(self):
        """The user fills a bill from the order and lowers the quantity BEFORE the first save."""
        discount = self._type('Disc', kind='discount')
        order = self._order([(self.ordered, 10.0, 100.0, self.tax5)])
        order._nc_set_charges({discount: 40.0})
        order.button_confirm()

        def new_bill(quantity, part=None):
            vals = [line._prepare_account_move_line() for line in order.order_line]
            for line, val in zip(order.order_line, vals):
                if not line.nc_charge_type_id:
                    val['quantity'] = quantity
                elif part is not None:
                    val['quantity'] = part
            return self.env['account.move'].create({
                'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': '2026-01-15',
                'invoice_line_ids': [Command.create(val) for val in vals]})

        first = new_bill(5.0)
        self.assertEqual(self._booked(first, discount), -20.0)
        second = new_bill(5.0)
        self.assertEqual(self._booked(first | second, discount), -40.0)
        (first | second).unlink()
        self.assertEqual(self._booked(new_bill(5.0, part=0.1), discount), -4.0, "typed by hand: kept")

    def _auto_complete(self, order, bill=None):
        """The bill screen's own Auto-complete: only the fields of the view reach the server."""
        form = Form(bill or self.env['account.move'].with_context(default_move_type='in_invoice'))
        form.invoice_date = '2026-01-15'
        form.partner_id = self.vendor
        form.purchase_vendor_bill_id = self.env['purchase.bill.union'].browse(-order.id)
        return form

    def test_auto_completed_bill_knows_its_charges(self):
        freight = self._type(sequence=2)
        discount = self._type('Disc', kind='discount', sequence=1)
        order = self._order([(self.ordered, 10.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 200.0, discount: 100.0})
        order.button_confirm()
        form = self._auto_complete(order)
        with form.invoice_line_ids.edit(0) as row:
            row.quantity = 5.0
        first = form.save()
        self.assertEqual(self._booked(first, freight), 200.0)
        self.assertEqual(self._booked(first, discount), -50.0, 'follows the five units')
        self.assertEqual(first._nc_goods_lines().product_id, self.ordered)
        self.assertAlmostEqual(first.amount_untaxed, 650.0)
        # added to a bill that was already saved
        second = self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': '2026-01-15'})
        self._auto_complete(order, second).save()
        self.assertEqual(self._booked(second, discount), -50.0)
        self.assertAlmostEqual((first | second).mapped('amount_untaxed')[0] + second.amount_untaxed, 1100.0)

    def test_auto_completed_bill_never_bills_a_charge_twice(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 100.0})
        order.button_confirm()
        first = self._auto_complete(order).save()
        first.button_cancel()
        second = self._auto_complete(order).save()
        self.assertEqual(self._booked(second, freight), 100.0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            first.button_draft()

    def test_line_matched_with_the_charge_afterwards(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 100.0})
        order.button_confirm()
        bill = self.env['account.move'].create({
            'move_type': 'in_invoice', 'partner_id': self.vendor.id, 'invoice_date': '2026-01-15',
            'invoice_line_ids': [Command.create({'name': 'Freight', 'quantity': 1.0, 'price_unit': 100.0,
                                                 'account_id': self.expense.id, 'tax_ids': []})]})
        bill.invoice_line_ids.purchase_line_id = self._charge(order)
        self.assertEqual(self._booked(bill, freight), 100.0)
        bill.invoice_line_ids.purchase_line_id = order.order_line - self._charge(order)
        self.assertFalse(bill.invoice_line_ids.nc_order_charge_type_id, 'matched with a product: an ordinary line')
