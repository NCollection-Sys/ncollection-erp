# -*- coding: utf-8 -*-
"""REQ-006 F.2: charges and discounts of a quotation / sales order, and how they reach full and partial invoices.
Synthetic data only."""
from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, TransactionCase, new_test_user, tagged
from odoo.tools import is_html_empty


@tagged('post_install', '-at_install', 'req006', 'nc_order_charges')
class TestSaleCharges(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.Type = cls.env['ncollection.invoice.adjustment.type']
        cls.Type.search([]).auto_add = False
        cls.income = cls.env['account.account'].create({
            'name': 'Synthetic Freight Income', 'code': 'NCFRT1', 'account_type': 'income_other'})
        cls.tax5 = cls.env['account.tax'].create({'name': 'CHG VAT 5', 'amount': 5.0, 'type_tax_use': 'sale'})
        cls.tax0 = cls.env['account.tax'].create({'name': 'CHG VAT 0', 'amount': 0.0, 'type_tax_use': 'sale'})
        cls.customer = cls.env['res.partner'].create({'name': 'Synthetic Customer'})
        # a database whose default price list is in another currency re-prices the item when its quantity changes
        cls.customer.specific_property_product_pricelist = cls.env['product.pricelist'].create({
            'name': 'Synthetic price list', 'currency_id': cls.company.currency_id.id})
        cls.item = cls._product('Synthetic Item', 'order')
        cls.shipped = cls._product('Synthetic Delivered Item', 'delivery')

    @classmethod
    def _product(cls, name, policy):
        return cls.env['product.product'].create({
            'name': name, 'type': 'service', 'invoice_policy': policy, 'list_price': 100.0,
            'taxes_id': [Command.set(cls.tax5.ids)]})

    def _type(self, name='Freight', **vals):
        return self.Type.create(dict({
            'name': name, 'kind': 'charge', 'value_mode': 'fixed', 'tax_mode': 'lines', 'applies_to': 'both',
            'account_id': self.income.id, 'company_id': self.company.id}, **vals))

    def _order(self, lines=None, confirm=False, **charges):
        """lines: [(product, qty, price, tax)]"""
        lines = lines or [(self.item, 3.0, 100.0, self.tax5)]
        order = self.env['sale.order'].create({'partner_id': self.customer.id, 'order_line': [
            Command.create({'product_id': product.id, 'product_uom_qty': qty, 'price_unit': price,
                            'tax_ids': [Command.set(tax.ids)]}) for product, qty, price, tax in lines]})
        if confirm:
            order.action_confirm()
        return order

    def _charge(self, order, type_=None):
        lines = order.order_line.filtered('nc_charge_type_id')
        return lines.filtered(lambda line: line.nc_charge_type_id == type_) if type_ else lines

    def _booked(self, invoices, type_):
        """Net tax-excluded money of the charge over these documents."""
        lines = invoices.invoice_line_ids.filtered(lambda line: line.nc_order_charge_type_id == type_)
        return round(sum(line.price_subtotal * (-1 if line.move_id.move_type == 'out_refund' else 1)
                         for line in lines), 2)

    def _deliver_and_invoice(self, order, delivered):
        order.order_line.filtered(lambda line: line.product_id == self.shipped).qty_delivered = delivered
        return order._create_invoices()

    # ------------------------------------------------------------------ on the order
    def test_charge_is_its_own_line_and_totals_are_right(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        line = self._charge(order)
        self.assertEqual(len(line), 1)
        self.assertEqual((line.product_uom_qty, line.price_subtotal, line.tax_ids), (1.0, 50.0, self.tax5))
        self.assertEqual(line.name, 'Freight')
        self.assertFalse(line.product_id.sale_ok, "the service behind a charge is never offered as a product")
        self.assertAlmostEqual(order.amount_untaxed, 350.0)
        self.assertAlmostEqual(order.amount_total, 367.5)
        self.assertFalse(order.nc_has_discount)
        self.assertAlmostEqual(order.nc_total_after_discount, 300.0, msg="charges are not part of it")
        order._nc_set_charges({freight: 80.0})
        self.assertEqual(self._charge(order), line, "the same charge, a new value")
        self.assertAlmostEqual(order.amount_untaxed, 380.0)
        order._nc_set_charges({freight: None})
        self.assertFalse(self._charge(order))
        self.assertAlmostEqual(order.amount_untaxed, 300.0)

    def test_percentages_follow_the_products(self):
        discount = self._type('Global discount', kind='discount', value_mode='percent', sequence=1)
        service = self._type('Service', value_mode='percent', basis='lines_after_discount', sequence=2)
        order = self._order([(self.item, 10.0, 100.0, self.tax5)])
        order._nc_set_charges({discount: 10.0, service: 5.0})
        self.assertAlmostEqual(self._charge(order, discount).price_subtotal, -100.0)
        self.assertAlmostEqual(self._charge(order, service).price_subtotal, 45.0, msg="5% of 1000 - 100")
        self.assertAlmostEqual(order.nc_total_discount, 100.0)
        self.assertAlmostEqual(order.nc_total_after_discount, 900.0)
        goods = order.order_line - self._charge(order)
        goods.product_uom_qty = 20.0
        self.assertAlmostEqual(self._charge(order, discount).price_subtotal, -200.0)
        self.assertAlmostEqual(self._charge(order, service).price_subtotal, 90.0)
        order.write({'order_line': [Command.create({
            'product_id': self.item.id, 'product_uom_qty': 1.0, 'price_unit': 1000.0,
            'tax_ids': [Command.set(self.tax5.ids)]})]})
        self.assertAlmostEqual(self._charge(order, discount).price_subtotal, -300.0)
        charges = self._charge(order)
        self.assertGreater(min(charges.mapped('sequence')), max((order.order_line - charges).mapped('sequence')))

    def test_same_figures_as_the_invoice_engine(self):
        """The order and a hand-made invoice with the same lines and charges give the same figures."""
        discount = self._type('Disc', kind='discount', value_mode='percent', sequence=1)
        freight = self._type('Freight', sequence=2)
        lines = [(self.item, 3.0, 33.33, self.tax5), (self.item, 1.0, 12.35, self.tax0)]
        order = self._order(lines)
        order._nc_set_charges({discount: 7.5, freight: 19.99})
        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': self.customer.id,
            'invoice_line_ids': [Command.create({'product_id': product.id, 'quantity': qty, 'price_unit': price,
                                                 'tax_ids': [Command.set(tax.ids)]})
                                 for product, qty, price, tax in lines],
            'nc_adjustment_ids': [Command.create({'type_id': discount.id, 'value': 7.5}),
                                  Command.create({'type_id': freight.id, 'value': 19.99})]})
        self.assertAlmostEqual(order.amount_untaxed, invoice.amount_untaxed)
        self.assertAlmostEqual(order.amount_tax, invoice.amount_tax)
        self.assertAlmostEqual(order.nc_total_discount, invoice.nc_total_discount)

    def test_tax_split_follows_the_product_taxes(self):
        freight = self._type()
        order = self._order([(self.item, 3.0, 100.0, self.tax5), (self.item, 1.0, 100.0, self.tax0)])
        order._nc_set_charges({freight: 10.0})
        parts = {line.tax_ids: line.price_subtotal for line in self._charge(order)}
        self.assertEqual(parts, {self.tax5: 7.5, self.tax0: 2.5})
        (order.order_line - self._charge(order))[1].tax_ids = self.tax5
        self.assertEqual(len(self._charge(order)), 1, "one tax group left, one line left")
        self.assertAlmostEqual(self._charge(order).price_subtotal, 10.0)

    def test_price_included_tax(self):
        included = self.env['account.tax'].create({
            'name': 'CHG 5 incl', 'amount': 5.0, 'type_tax_use': 'sale', 'price_include_override': 'tax_included'})
        freight = self._type()
        order = self._order([(self.item, 1.0, 105.0, included)])
        order._nc_set_charges({freight: 100.0})
        self.assertAlmostEqual(self._charge(order).price_subtotal, 100.0, msg="the value is before tax")
        self.assertAlmostEqual(order.amount_total, 210.0)

    def test_fixed_taxes_go_through_the_fiscal_position(self):
        freight = self._type(tax_mode='fixed', tax_ids=[Command.set(self.tax5.ids)])
        order = self._order()
        position = self.env['account.fiscal.position'].create({'name': 'Synthetic export'})
        self.tax0.write({'fiscal_position_ids': [Command.set(position.ids)],
                         'original_tax_ids': [Command.set(self.tax5.ids)]})
        order._nc_set_charges({freight: 10.0})
        self.assertEqual(self._charge(order).tax_ids, self.tax5)
        order.fiscal_position_id = position
        order.action_update_taxes()
        self.assertEqual(self._charge(order).tax_ids, self.tax0)
        self.assertAlmostEqual(self._charge(order).price_subtotal, 10.0)

    def test_update_prices_and_quantity_never_touch_a_charge(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        order.action_update_prices()
        self.assertAlmostEqual(self._charge(order).price_subtotal, 50.0)

    def test_duplicate_quotation(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        copy = order.copy()
        self.assertEqual(self._charge(copy).nc_charge_type_id, freight)
        self.assertAlmostEqual(copy.amount_untaxed, 350.0)

    def test_form_saves_charges_with_the_lines(self):
        discount = self._type('Disc', kind='discount', value_mode='percent')
        order = self._order()
        order._nc_set_charges({discount: 10.0})
        with Form(order) as form:
            with form.order_line.edit(0) as row:
                row.product_uom_qty = 5.0
            with form.order_line.edit(1) as row:
                self.assertAlmostEqual(row.price_unit, -50.0, msg="follows live, before saving")
        self.assertAlmostEqual(self._charge(order).price_subtotal, -50.0)
        self.assertAlmostEqual(order.amount_untaxed, 450.0)

    def test_dialog(self):
        freight, order = self._type(default_value=25.0), self._order()
        vendor_only = self._type('Vendor only', applies_to='vendor')
        wizard = self.env['ncollection.order.charges'].browse(order.action_nc_charges()['res_id'])
        self.assertIn(freight, wizard.line_ids.type_id)
        self.assertNotIn(vendor_only, wizard.line_ids.type_id)
        row = wizard.line_ids.filtered(lambda line: line.type_id == freight)
        self.assertEqual((row.selected, row.value), (False, 25.0))
        row.selected = True
        wizard.action_apply()
        self.assertAlmostEqual(self._charge(order).price_subtotal, 25.0)

    # ------------------------------------------------------------------ guards
    def test_a_charge_line_is_not_edited_by_hand(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        line = self._charge(order)
        for vals in ({'price_unit': 999.0}, {'discount': 100.0}, {'nc_amount': 1.0},
                     {'product_id': self.item.id}, {'nc_charge_type_id': False}):
            with self.assertRaises(UserError, msg=str(vals)):
                line.write(vals)
        order.write({'order_line': [Command.update(line.id, {'price_unit': 999.0})]})
        self.assertAlmostEqual(line.price_subtotal, 50.0, msg="saving a form cannot re-price it either")
        for quantity in (2.0, -1.0):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                line.product_uom_qty = quantity

    def test_access(self):
        freight, order = self._type(), self._order()
        seller = new_test_user(self.env, 'chg_seller', groups='sales_team.group_sale_salesman')
        order.user_id = seller
        order.with_user(seller)._nc_set_charges({freight.with_user(seller): 50.0})
        self.assertAlmostEqual(order.amount_untaxed, 350.0)
        with self.assertRaises(AccessError):
            freight.with_user(seller).default_value = 1.0
        outsider = new_test_user(self.env, 'chg_outsider', groups='base.group_user')
        with self.assertRaises(AccessError):
            self.env['ncollection.order.charges'].with_user(outsider).create(
                {'res_model': 'sale.order', 'res_id': order.id})
        with self.assertRaises(UserError):
            self.env['ncollection.order.charges'].create({'res_model': 'res.partner', 'res_id': self.customer.id})

    # ------------------------------------------------------------------ full invoicing
    def test_full_invoice(self):
        freight = self._type(sequence=2)
        discount = self._type('Disc', kind='discount', value_mode='percent', sequence=1)
        order = self._order()
        order._nc_set_charges({freight: 50.0, discount: 10.0})
        order.action_confirm()
        invoice = order._create_invoices()
        self.assertAlmostEqual(invoice.amount_untaxed, order.amount_untaxed)
        self.assertAlmostEqual(invoice.amount_total, order.amount_total)
        line = invoice.invoice_line_ids.filtered(lambda aml: aml.nc_order_charge_type_id == freight)
        self.assertEqual(line.account_id, self.income, "booked on the charge's own account")
        self.assertAlmostEqual(invoice.nc_total_discount, 30.0)
        self.assertAlmostEqual(invoice.nc_total_after_discount, 270.0)
        invoice.action_post()
        self.assertEqual(order.invoice_status, 'invoiced')
        with self.assertRaises(UserError):
            order._create_invoices()

    def test_auto_added_definition_is_not_charged_twice(self):
        freight = self._type(auto_add=True, default_value=50.0)
        order = self._order()
        order._nc_set_charges({freight: 50.0})
        order.action_confirm()
        invoice = order._create_invoices()
        self.assertFalse(invoice.nc_adjustment_ids.filtered(lambda adj: adj.type_id == freight))
        self.assertAlmostEqual(invoice.amount_untaxed, 350.0)

    # ------------------------------------------------------------------ partial invoicing
    def test_whole_charge_on_the_first_invoice_only(self):
        freight = self._type()
        order = self._order([(self.shipped, 3.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 50.0})
        order.action_confirm()
        self.assertEqual(self._charge(order).qty_to_invoice, 0.0, "nothing delivered: the charge waits")
        self.assertEqual(order.invoice_status, 'no')
        first = self._deliver_and_invoice(order, 1.0)
        self.assertAlmostEqual(first.amount_untaxed, 150.0)
        second = self._deliver_and_invoice(order, 3.0)
        self.assertAlmostEqual(second.amount_untaxed, 200.0)
        self.assertEqual(self._booked(first | second, freight), 50.0)
        self.assertEqual(order.invoice_status, 'invoiced')

    def test_proportional_parts_add_up_to_the_cent(self):
        freight = self._type(order_invoicing='prorata', sequence=2)
        discount = self._type('Disc', kind='discount', sequence=1)
        for amount, given in ((100.0, 10.0), (99.99, 33.37), (0.05, 0.02), (1234.56, 100.01)):
            order = self._order([(self.shipped, 7.0, 100.0, self.tax5)])
            order._nc_set_charges({freight: amount, discount: given})
            order.action_confirm()
            invoices = self.env['account.move']
            for delivered in (1.0, 3.0, 4.0, 7.0):
                invoice = self._deliver_and_invoice(order, delivered)
                self.assertGreaterEqual(invoice.amount_untaxed, 0.0)
                invoice.action_post()
                invoices |= invoice
                self.assertLessEqual(self._booked(invoices, freight), amount + 0.001, "never over-charged")
            self.assertEqual(self._booked(invoices, freight), amount)
            self.assertEqual(self._booked(invoices, discount), -given)
            self.assertAlmostEqual(sum(invoices.mapped('amount_untaxed')), order.amount_untaxed)
            self.assertEqual(order.invoice_status, 'invoiced')
            self.assertFalse(any(order.order_line.mapped('qty_to_invoice')))

    def test_discount_never_makes_a_small_first_invoice_negative(self):
        discount = self._type('Disc', kind='discount')
        order = self._order([(self.shipped, 10.0, 100.0, self.tax5)])
        order._nc_set_charges({discount: 500.0})
        order.action_confirm()
        invoice = self._deliver_and_invoice(order, 1.0)
        self.assertEqual(invoice.move_type, 'out_invoice')
        self.assertAlmostEqual(invoice.amount_untaxed, 50.0)

    def test_draft_quantity_edit_moves_the_proportional_part(self):
        freight = self._type(order_invoicing='prorata')
        order = self._order([(self.item, 4.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 100.0})
        order.action_confirm()
        first = order._create_invoices()
        goods = first.invoice_line_ids.filtered(lambda line: line.product_id == self.item)
        goods.quantity = 1.0
        self.assertEqual(self._booked(first, freight), 25.0)
        first.action_post()
        second = order._create_invoices()
        self.assertEqual(self._booked(second, freight), 75.0)
        self.assertEqual(self._booked(first | second, freight), 100.0)

    def test_part_lowered_or_removed_on_a_draft_is_proposed_again(self):
        freight = self._type()
        order = self._order([(self.shipped, 3.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 100.0})
        order.action_confirm()
        first = self._deliver_and_invoice(order, 1.0)
        first.invoice_line_ids.filtered('nc_order_charge_type_id').quantity = 0.4
        first.action_post()
        second = self._deliver_and_invoice(order, 2.0)
        self.assertEqual(self._booked(second, freight), 60.0, "only what is left")
        second.invoice_line_ids.filtered('nc_order_charge_type_id').unlink()
        second.action_post()
        third = self._deliver_and_invoice(order, 3.0)
        self.assertEqual(self._booked(third, freight), 60.0)
        self.assertEqual(self._booked(first | second | third, freight), 100.0)

    def test_over_invoicing_is_refused(self):
        freight = self._type()
        order = self._order([(self.shipped, 3.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 100.0})
        order.action_confirm()
        first = self._deliver_and_invoice(order, 1.0)
        line = first.invoice_line_ids.filtered('nc_order_charge_type_id')
        with self.assertRaises(ValidationError), self.cr.savepoint():
            line.quantity = 1.5
        line.quantity = 0.5
        second = self._deliver_and_invoice(order, 2.0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            second.invoice_line_ids.filtered('nc_order_charge_type_id').quantity = 0.6

    def test_value_is_final_once_a_part_is_invoiced(self):
        service = self._type('Service', value_mode='percent', order_invoicing='prorata')
        order = self._order([(self.shipped, 4.0, 100.0, self.tax5)])
        order._nc_set_charges({service: 10.0})
        order.action_confirm()
        first = self._deliver_and_invoice(order, 1.0)
        with self.assertRaises(UserError):
            order._nc_set_charges({service: 20.0})
        (order.order_line - self._charge(order)).product_uom_qty = 8.0
        self.assertAlmostEqual(self._charge(order).price_subtotal, 40.0)
        second = self._deliver_and_invoice(order, 8.0)
        self.assertEqual(self._booked(first | second, service), 40.0)

    def test_confirmed_order_charge_taken_off_before_invoicing(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        order.action_confirm()
        order._nc_set_charges({freight: None})
        self.assertAlmostEqual(order.amount_untaxed, 300.0)
        invoice = order._create_invoices()
        self.assertFalse(invoice.invoice_line_ids.filtered('nc_order_charge_type_id'))
        self.assertEqual(order.invoice_status, 'invoiced')

    # ------------------------------------------------------------------ cancel, credit note, other flows
    def test_cancelled_and_credited_invoices_give_the_charge_back(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        order.action_confirm()
        invoice = order._create_invoices()
        invoice.button_cancel()
        again = order._create_invoices()
        self.assertEqual(self._booked(again, freight), 50.0)
        again.action_post()
        refund = again._reverse_moves([{'invoice_date': again.invoice_date}])
        self.assertAlmostEqual(refund.amount_untaxed, again.amount_untaxed)
        self.assertEqual(self._booked(again | refund, freight), 0.0)
        refund.action_post()
        third = order._create_invoices()
        self.assertEqual(self._booked(again | refund | third, freight), 50.0)

    def test_partial_credit_note_gives_back_the_proportional_part(self):
        discount = self._type('Disc', kind='discount')
        order = self._order([(self.item, 4.0, 100.0, self.tax5)])
        order._nc_set_charges({discount: 40.0})
        order.action_confirm()
        invoice = order._create_invoices()
        invoice.action_post()
        refund = invoice._reverse_moves([{'invoice_date': invoice.invoice_date}])
        refund.invoice_line_ids.filtered(lambda line: line.product_id == self.item).quantity = 1.0
        self.assertEqual(self._booked(refund, discount), 10.0)
        self.assertAlmostEqual(refund.amount_untaxed, 90.0)

    # ------------------------------------------------------------------ found by the independent review
    def test_lowering_a_proportional_charge_stops_it_and_credits_nothing(self):
        freight = self._type(order_invoicing='prorata')
        order = self._order([(self.shipped, 10.0, 100.0, self.tax5)], confirm=True)
        order._nc_set_charges({freight: 100.0})
        first = self._deliver_and_invoice(order, 4.0)
        self.assertEqual(self._booked(first, freight), 40.0)
        charge = self._charge(order)
        charge.product_uom_qty = 0.4
        self.assertEqual(charge.qty_to_invoice, 0.0)
        order.order_line.filtered(lambda line: line.product_id == self.shipped).qty_delivered = 5.0
        order._create_invoices(final=True)
        self.assertEqual(self._booked(order.invoice_ids, freight), 40.0)

    def test_ordering_more_never_credits_an_invoiced_part(self):
        discount = self._type('Disc', kind='discount')
        order = self._order([(self.shipped, 4.0, 100.0, self.tax5)], confirm=True)
        order._nc_set_charges({discount: 40.0})
        self._deliver_and_invoice(order, 2.0)
        order.order_line.filtered(lambda line: line.product_id == self.shipped).product_uom_qty = 8.0
        self.assertEqual(self._charge(order).qty_to_invoice, 0.0)
        self._deliver_and_invoice(order, 8.0)
        self.assertEqual(self._booked(order.invoice_ids, discount), -40.0)

    def test_a_cancelled_invoice_cannot_come_back_beside_its_replacement(self):
        freight, order = self._type(), self._order(confirm=True)
        order._nc_set_charges({freight: 50.0})
        first = order._create_invoices()
        first.button_cancel()
        second = order._create_invoices()
        self.assertEqual(self._booked(second, freight), 50.0)
        with self.assertRaises(ValidationError):
            first.button_draft()

    def test_a_credit_note_cannot_go_once_the_charge_is_invoiced_again(self):
        freight, order = self._type(), self._order(confirm=True)
        order._nc_set_charges({freight: 100.0})
        first = order._create_invoices()
        first.action_post()
        refund = first._reverse_moves([{'invoice_date': first.invoice_date}])
        second = order._create_invoices()
        self.assertEqual(self._booked(first | refund | second, freight), 100.0)
        with self.assertRaises(ValidationError), self.cr.savepoint():
            refund.button_cancel()
        with self.assertRaises(ValidationError), self.cr.savepoint():
            refund.unlink()
        second.unlink()
        refund.unlink()                                          # nothing was invoiced again: free to go
        self.assertEqual(self._charge(order).qty_invoiced, 1.0)

    def test_the_part_left_is_invoiced_after_all_products(self):
        freight, order = self._type(), self._order(confirm=True)
        order._nc_set_charges({freight: 100.0})
        first = order._create_invoices()
        first.invoice_line_ids.filtered('nc_order_charge_type_id').quantity = 0.4
        self.assertAlmostEqual(self._charge(order).qty_to_invoice, 0.6)
        self.assertEqual(self._booked(first | order._create_invoices(), freight), 100.0)

    def test_discount_on_all_order_lines(self):
        """Odoo's Discount button writes one percentage on every line: the products get it, the charges follow."""
        freight, service = self._type(), self._type('Service', value_mode='percent', basis='lines_after_discount')
        order = self._order([(self.item, 10.0, 100.0, self.tax5)])
        order._nc_set_charges({freight: 50.0, service: 10.0})
        self.env['sale.order.discount'].create({
            'sale_order_id': order.id, 'discount_type': 'sol_discount', 'discount_percentage': 0.1,
        }).action_apply_discount()
        self.assertEqual(self._charge(order, freight).price_subtotal, 50.0)
        self.assertEqual(self._charge(order, service).price_subtotal, 90.0)
        self.assertAlmostEqual(order.amount_untaxed, 1040.0)

    def test_the_copy_of_a_lowered_charge_is_whole(self):
        freight, order = self._type(), self._order(confirm=True)
        order._nc_set_charges({freight: 100.0})
        order._create_invoices().invoice_line_ids.filtered('nc_order_charge_type_id').quantity = 0.4
        self._charge(order).product_uom_qty = 0.4
        self.assertEqual(self._charge(order.copy()).price_subtotal, 100.0)

    def test_percentage_is_calculated_again_after_its_invoice_is_deleted(self):
        discount = self._type('Disc', kind='discount', value_mode='percent')
        order = self._order([(self.item, 10.0, 100.0, self.tax5)], confirm=True)
        order._nc_set_charges({discount: 10.0})
        order._create_invoices().unlink()
        order.order_line.filtered(lambda line: line.product_id == self.item).product_uom_qty = 20.0
        self.assertEqual(self._booked(order._create_invoices(), discount), -200.0)
        # changed WHILE the draft existed
        order.invoice_ids.unlink()
        order._create_invoices()
        order.order_line.filtered(lambda line: line.product_id == self.item).product_uom_qty = 30.0
        order.invoice_ids.unlink()
        self.assertEqual(self._booked(order._create_invoices(), discount), -300.0)

    def test_each_tax_part_goes_with_its_own_products(self):
        discount = self._type('Disc', kind='discount')
        order = self._order([(self.shipped, 1.0, 100.0, self.tax5), (self.shipped, 1.0, 100.0, self.tax0)],
                            confirm=True)
        order._nc_set_charges({discount: 20.0})
        goods = order.order_line - self._charge(order)
        goods[0].qty_delivered = 1.0
        first = order._create_invoices()
        self.assertEqual((first.amount_untaxed, first.amount_tax), (90.0, 4.5))
        goods[1].qty_delivered = 1.0
        second = order._create_invoices()
        self.assertEqual((second.amount_untaxed, second.amount_tax), (90.0, 0.0))

    def test_price_included_parts_add_up_to_the_cent(self):
        included = self.env['account.tax'].create({
            'name': 'CHG VAT 5 incl', 'amount': 5.0, 'type_tax_use': 'sale', 'price_include_override': 'tax_included'})
        freight = self._type(order_invoicing='prorata')
        for value in (5.0, 7.77, 19.99, 0.05):
            with self.subTest(value=value):
                order = self._order([(self.shipped, 3.0, 105.0, included)], confirm=True)
                order._nc_set_charges({freight: value})
                for delivered in (1.0, 2.0, 3.0):
                    self._deliver_and_invoice(order, delivered)
                self.assertEqual(self._booked(order.invoice_ids, freight), value)

    def test_charge_on_free_products_keeps_its_tax(self):
        freight = self._type(tax_ids=[Command.set(self.tax5.ids)])
        order = self._order([(self.item, 1.0, 0.0, self.tax5)])
        order._nc_set_charges({freight: 50.0})
        self.assertAlmostEqual(order.amount_tax, 2.5)

    def test_final_value_is_refused_over_rpc_and_the_context_key_is_no_way_round(self):
        freight, order = self._type(), self._order(confirm=True)
        order._nc_set_charges({freight: 50.0})
        order._create_invoices()
        with self.assertRaises(UserError):
            self._charge(order).write({'nc_charge_value': 1.0})
        with self.assertRaises(UserError):
            self._charge(order).with_context(nc_charge_sync=True).write({'price_unit': 1.0})

    def test_a_client_context_key_never_stops_the_calculation(self):
        discount, order = self._type('Global discount', kind='discount', value_mode='percent'), self._order(
            [(self.item, 10.0, 100.0, self.tax5)])
        order._nc_set_charges({discount: 10.0})
        goods = order.order_line - self._charge(order)
        goods.with_context(nc_charge_form_save=True).write({'product_uom_qty': 5.0})
        self.assertAlmostEqual(self._charge(order).price_subtotal, -50.0)

    def test_a_credit_line_linked_by_hand_is_guarded_too(self):
        """The delete guard follows the link to the order, as the create guard does, not the copied charge marker."""
        freight, order = self._type(), self._order(confirm=True)
        order._nc_set_charges({freight: 100.0})
        first = order._create_invoices()
        first.action_post()
        refund = first._reverse_moves([{'invoice_date': first.invoice_date}])
        refund.invoice_line_ids.filtered('nc_order_charge_type_id').nc_order_charge_type_id = False
        order._create_invoices()
        with self.assertRaises(ValidationError), self.cr.savepoint():
            refund.unlink()

    def test_down_payment_then_final_invoice(self):
        freight, order = self._type(), self._order()
        order._nc_set_charges({freight: 50.0})
        order.action_confirm()
        wizard = self.env['sale.advance.payment.inv'].with_context(
            active_model='sale.order', active_ids=order.ids, active_id=order.id)
        wizard.create({'advance_payment_method': 'percentage', 'amount': 20.0}).create_invoices()
        down = order.invoice_ids
        self.assertAlmostEqual(down.amount_untaxed, 70.0, msg="20% of 350, the charge included")
        down.action_post()
        wizard.create({'advance_payment_method': 'delivered'}).create_invoices()
        final = order.invoice_ids - down
        self.assertEqual(self._booked(final, freight), 50.0)
        self.assertAlmostEqual(final.amount_untaxed, 280.0)

    def test_two_orders_on_one_invoice(self):
        freight = self._type()
        orders = self._order() | self._order()
        for order in orders:
            order._nc_set_charges({freight: 50.0})
            order.action_confirm()
        invoice = orders._create_invoices()
        self.assertEqual(len(invoice), 1)
        self.assertEqual(self._booked(invoice, freight), 100.0)
        rows = [row for row in invoice._nc_report_adjustments() if row['name'] == 'Freight']
        self.assertEqual([row['subtotal'] for row in rows], [100.0], "one printed row")

    def test_order_without_charges_is_untouched(self):
        order = self._order(confirm=True)
        order._nc_sync_charges()
        invoice = order._create_invoices()
        self.assertEqual(len(order.order_line), 1)
        self.assertFalse(invoice.invoice_line_ids.filtered('nc_order_charge_type_id'))
        self.assertAlmostEqual(invoice.amount_untaxed, 300.0)

    # ------------------------------------------------------------------ printing
    def _render(self, xmlid, record):
        return self.env['ir.actions.report']._render_qweb_html(xmlid, record.ids)[0].decode()

    def test_printed_once_in_its_own_section(self):
        freight = self._type('Freight Synthetic')
        order = self._order([(self.item, 3.0, 100.0, self.tax5)])
        order.write({'order_line': [Command.create({'display_type': 'line_section', 'name': 'Goods', 'sequence': 1})]})
        order._nc_set_charges({freight: 50.0})
        html = self._render('sale.report_saleorder', order)
        self.assertEqual(html.count('Freight Synthetic'), 1)
        self.assertIn('o_nc_adjustments', html)
        section = order.order_line.filtered(lambda line: line.display_type == 'line_section')
        self.assertAlmostEqual(section._get_section_totals('price_subtotal'), 300.0, msg="not in the section total")
        portal = self.env['ir.qweb']._render('sale.sale_order_portal_content', {
            'sale_order': order, 'report_type': 'html', 'product_documents': order._get_product_documents(),
            'invoices': order.invoice_ids, 'is_html_empty': is_html_empty})
        self.assertEqual(str(portal).count('Freight Synthetic'), 1)
        order.action_confirm()
        invoice = order._create_invoices()
        html = self._render('account.report_invoice', invoice)
        self.assertEqual(html.count('Freight Synthetic'), 1)
