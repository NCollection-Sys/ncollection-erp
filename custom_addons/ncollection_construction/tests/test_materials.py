# -*- coding: utf-8 -*-
"""Purchase and Inventory are optional. CI installs both, so a skip here fails its skip gate; without them, the entry
points must say what is missing, which is tested too."""
import unittest

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestMaterialsWithoutStock(ConstructionCommon):

    def test_missing_application_is_said(self):
        product = self.env['product.product'].create({'name': 'NC Cement'})
        request = self.env[M % 'material.request'].with_user(self.users['site_engineer']).create({
            'project_id': self.project.id,
            'line_ids': [Command.create({'product_id': product.id, 'quantity': 5, 'vendor_id': self.sub.id})]})
        self.approve(request, 'site_engineer')
        if 'purchase.order' not in self.env:
            with self.assertRaisesRegex(UserError, 'Purchase'):
                request.with_user(self.users['procurement']).action_create_rfq()
        move = self.env[M % 'material.move'].with_user(self.users['storekeeper']).create({
            'project_id': self.project.id, 'line_ids': [Command.create({'product_id': product.id, 'quantity': 5})]})
        if 'stock.picking' not in self.env:
            with self.assertRaisesRegex(UserError, 'Inventory'):
                move.action_submit()


@tagged('post_install', '-at_install', 'nc_construction')
class TestMaterials(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'stock.picking' not in cls.env or 'purchase.order' not in cls.env:
            raise unittest.SkipTest('Purchase and Inventory are not installed in this database')
        cls.users['procurement'].group_ids += cls.env.ref('purchase.group_purchase_user')
        cls.cement = cls.env['product.product'].create({'name': 'NC Cement', 'is_storable': True,
                                                        'standard_price': 10})
        cls.contract = cls._make_contract([('A', 100, 100)], approve=False, tax_ids=False).with_env(cls.env)
        cls.contract.boq_ids.line_ids.resource_ids = [Command.create({
            'kind': 'material', 'product_id': cls.cement.id, 'name': 'Cement', 'factor': 2, 'unit_cost': 10})]
        cls.approve(cls.contract)

    def request(self, approve=True):
        doc = self.env[M % 'material.request'].with_user(self.users['procurement']).create(
            {'project_id': self.project.id})
        doc.action_from_plan()
        if approve:
            self.approve(doc, 'procurement')
        return doc.with_env(self.env)

    def orders(self, doc):
        return doc.line_ids.allocation_ids._purchase_lines().order_id

    def receive(self, order, quantity):
        if order.state != 'purchase':
            order.button_confirm()
        picking = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
        picking.move_ids.quantity = quantity
        picking.move_ids.picked = True
        picking.with_context(skip_backorder=True).button_validate()
        self.env.invalidate_all()

    def move(self, kind, quantity, approve=True):
        doc = self.env[M % 'material.move'].with_user(self.users['storekeeper']).create({
            'project_id': self.project.id, 'kind': kind, 'date': '2026-03-15', 'line_ids': [Command.create({
                'product_id': self.cement.id, 'item_id': self.item(self.contract).id, 'quantity': quantity})]})
        return self.approve(doc, 'storekeeper').with_env(self.env) if approve else doc

    def plan(self):
        return self.env[M % 'material.plan']._rows(self.project)[0]

    def onhand(self, location):
        return self.cement.with_context(location=location.id).qty_available

    def test_request_to_site(self):
        doc = self.request()
        self.assertEqual(doc.line_ids.quantity, 200)
        self.assertFalse(self.request(approve=False).line_ids, 'asking again asks for nothing')
        buyer = doc.with_user(self.users['procurement'])
        with self.assertRaises(UserError):
            buyer.action_create_rfq()
        buyer.line_ids.vendor_id = self.sub.id
        buyer.action_create_rfq()
        order = self.orders(doc)
        self.assertEqual((order.state, order.order_line.product_qty, order.order_line.analytic_distribution),
                         ('draft', 200, False))
        with self.assertRaises(UserError):
            buyer.action_create_rfq()
        order.order_line.price_unit = 10
        self.receive(order, 150)
        self.assertEqual((doc.line_ids.ordered_qty, doc.line_ids.received_qty), (200, 150))
        self.receive(order, 50)
        self.assertEqual(doc.purchase_status, 'received')
        cost = self.env[M % 'cost']
        self.assertEqual((cost._summary(self.project)['actual'], cost._summary(self.project)['committed']), (0, 2000),
                         'bought is not used')
        store = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1).lot_stock_id
        with self.assertRaises(UserError):
            self.move('transfer', 201)
        self.move('transfer', 120)
        site = self.project._nc_site_location()
        self.assertEqual((self.onhand(store), self.onhand(site)), (80, 120))
        with self.assertRaises(UserError):
            self.move('consume', 121)
        used = self.move('consume', 100)
        self.assertEqual((self.onhand(store), self.onhand(site)), (80, 20))
        self.assertEqual((used.line_ids.value, cost._summary(self.project)['actual'],
                          cost._summary(self.project)['committed']),
                         (1000, 1000, 1000))
        row = self.plan()
        self.assertEqual((row['planned'], row['used'], row['site'], row['available'], row['to_request']),
                         (200, 100, 20, 100, 0))
        self.move('waste', 5)
        self.assertEqual((self.plan()['to_request'], self.plan()['shortage']), (0, 0))
        self.move('return', 15)
        self.assertEqual((self.onhand(store), self.onhand(site)), (95, 0))

    def test_real_time_valuation_counts_once(self):
        self.cement.categ_id = self.env['product.category'].create({'name': 'NC real time',
                                                                    'property_valuation': 'real_time',
                                                                    'property_cost_method': 'fifo'})
        doc = self.request()
        doc.with_user(self.users['procurement']).line_ids.vendor_id = self.sub.id
        doc.with_user(self.users['procurement']).action_create_rfq()
        order = self.orders(doc)
        order.order_line.price_unit = 10
        self.receive(order, 200)
        self.move('transfer', 120)
        self.move('consume', 100)
        self.assertEqual(self.env[M % 'cost']._summary(self.project)['actual'], 1000)
        self.assertEqual(self.ledger('material_cost'), 1000)

    def test_a_quotation_commits_nothing_and_inventory_returns_count(self):
        doc = self.request()
        buyer = doc.with_user(self.users['procurement'])
        buyer.line_ids.vendor_id = self.sub.id
        buyer.action_create_rfq()
        order = self.orders(doc)
        order.order_line.price_unit = 10
        Cost = self.env[M % 'cost']
        self.assertEqual(Cost._summary(self.project)['committed'], 0)
        self.receive(order, 200)
        self.move('transfer', 120)
        used = self.move('consume', 100)
        picking = self.env['stock.picking'].browse(used.picking_ref)
        wizard = self.env['stock.return.picking'].with_context(
            active_id=picking.id, active_ids=picking.ids, active_model='stock.picking').create({})
        wizard.product_return_moves.quantity = 40
        back = self.env['stock.picking'].browse(wizard.action_create_returns()['res_id'])
        back.move_ids.picked = True
        back.button_validate()
        self.env.invalidate_all()
        row = self.plan()
        self.assertEqual((row['used'], row['site'], self.onhand(self.project._nc_site_location())), (60, 60, 60))
        rows = self.env[M % 'report'].with_user(self.users['manager']).run(
            'consumption', {'project_ids': self.project.ids})['rows']
        self.assertEqual(sorted(row['cells'][7] for row in rows), [60, 120])
        self.assertEqual((Cost._summary(self.project)['actual'], Cost._summary(self.project)['committed']),
                         (600, 1400))

    def test_split_and_cancelled_orders(self):
        doc = self.request()
        buyer = doc.with_user(self.users['procurement'])
        buyer.line_ids.vendor_id = self.sub.id
        buyer.action_create_rfq()
        self.orders(doc).button_cancel()
        self.env.invalidate_all()
        self.assertEqual((doc.line_ids.ordered_qty, doc.purchase_status), (0, 'none'))
        buyer.action_create_rfq()
        self.assertEqual(doc.line_ids.ordered_qty, 200)
        with self.assertRaises(UserError):
            doc.with_user(self.users['manager']).action_cancel()

    def test_merged_orders_keep_the_link(self):
        docs = []
        for quantity in (30, 50):
            doc = self.env[M % 'material.request'].with_user(self.users['procurement']).create({
                'project_id': self.project.id, 'line_ids': [Command.create({
                    'product_id': self.cement.id, 'quantity': quantity, 'vendor_id': self.sub.id,
                    'item_id': self.item(self.contract).id})]})
            self.approve(doc, 'procurement')
            doc.action_create_rfq()
            docs.append(doc.with_env(self.env))
        orders = self.orders(docs[0]) | self.orders(docs[1])
        orders.action_merge()
        self.env.invalidate_all()
        kept = orders.filtered(lambda o: o.state != 'cancel')
        self.assertEqual((len(kept), kept.order_line.product_qty), (1, 80))
        self.assertEqual([d.line_ids.ordered_qty for d in docs], [30, 50])
        self.receive(kept, 40)
        self.assertEqual([d.line_ids.received_qty for d in docs], [30, 10])

    def test_material_deducted_from_subcontractor_once(self):
        item = self.item(self.contract)
        sub = self._make_contract([('A', 100, 25, 0, item)], 'subcontract', owner_contract_id=self.contract.id,
                                  tax_ids=False)
        self.env['stock.quant']._update_available_quantity(self.cement, self.project._nc_site_location(), 50)
        issue = self.env[M % 'material.move'].with_user(self.users['storekeeper']).create({
            'project_id': self.project.id, 'kind': 'consume', 'subcontract_id': sub.id, 'date': '2026-03-10',
            'line_ids': [Command.create({'product_id': self.cement.id, 'item_id': item.id, 'quantity': 10})]})
        self.approve(issue, 'storekeeper')
        self.measure(self.contract, 40, subcontract=sub)
        line = {'name': 'Cement issued', 'kind': 'material', 'amount': 100,
                'material_line_id': issue.sudo().line_ids.id}
        first = self.certify(sub, 20, deduction_ids=[Command.create(line)])
        self.assertEqual(first.net_amount, 400)
        with self.assertRaises(UserError):
            self.certify(sub, 20, deduction_ids=[Command.create(line)])
        self.invoice(first)
        self.assertEqual(self.ledger('material_cost'), -100, 'charged back where it was spent')
