# -*- coding: utf-8 -*-
"""One project from its opening to its last payment: the 26 steps of the acceptance scenario, with its exact figures.
Tax is zero here on purpose (quantities and money stay readable); taxes have their own tests."""
import logging
import unittest

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import M, ConstructionCommon

_logger = logging.getLogger(__name__)


@tagged('post_install', '-at_install', 'nc_construction')
class TestLifecycle(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if 'stock.picking' not in cls.env or 'purchase.order' not in cls.env:
            raise unittest.SkipTest('Purchase and Inventory are not installed in this database')
        cls.users['procurement'].group_ids += cls.env.ref('purchase.group_purchase_user')
        cls.cement = cls.env['product.product'].create({'name': 'NC Cement', 'is_storable': True,
                                                        'standard_price': 10})

    def step(self, number, text, record=None):
        _logger.info('NC-26 step %s: %s %s', number, text, record and '%s %s' % (record._name, record.ids) or '')

    def spend(self, amount, date):
        custody = self.env[M % 'custody'].with_user(self.users['site_engineer']).create({
            'project_id': self.project.id, 'partner_id': self.holder.id, 'amount': amount, 'purpose': 'Site costs',
            'date': date})
        self.approve(custody, 'site_engineer')
        self.env[M % 'pay.wizard'].with_user(self.users['accountant']).create({
            'operation': 'disburse', 'custody_id': custody.id, 'amount': amount, 'journal_id': self.bank.id,
            'date': date}).action_confirm()
        expense = self.env[M % 'expense'].with_user(self.users['site_engineer']).create({
            'title': 'Site costs', 'project_id': self.project.id, 'date': date, 'custody_id': custody.id,
            'funding': 'custody',
            'line_ids': [Command.create({'name': 'Site costs', 'kind': 'other', 'amount': amount})]})
        return self.approve(expense, 'site_engineer')

    def stock_move(self, kind, quantity):
        move = self.env[M % 'material.move'].with_user(self.users['storekeeper']).create({
            'project_id': self.project.id, 'kind': kind, 'date': '2026-02-15', 'line_ids': [Command.create({
                'product_id': self.cement.id, 'item_id': self.item(self.contract).id, 'quantity': quantity})]})
        return self.approve(move, 'storekeeper')

    def test_the_26_steps(self):
        summary = lambda: self.env[M % 'cost']._summary(self.project)     # noqa: E731
        # 1-5: the project, its contract, the BOQ, the rate analysis and the budget
        contract = self._make_contract([('A', 100, 100)], approve=False, retention_percent=5, advance_amount=500,
                                       advance_recovery_percent=10, tax_ids=False, date_start='2026-01-01',
                                       date_end='2026-12-31')
        self.contract = contract
        contract.with_env(self.env).boq_ids.line_ids.resource_ids = [
            Command.create({'kind': 'material', 'product_id': self.cement.id, 'factor': 2, 'unit_cost': 10}),
            Command.create({'kind': 'subcontract', 'name': 'Installation', 'factor': 1, 'unit_cost': 25}),
            Command.create({'kind': 'equipment', 'name': 'Site costs', 'factor': 1, 'unit_cost': 25})]
        self.approve(contract)
        budget = self.env[M % 'budget'].with_user(self.users['cost_controller']).create(
            {'contract_id': contract.id, 'date': '2026-01-02'})
        budget.action_from_estimate()
        self.approve(budget, 'cost_controller')
        self.project.with_user(self.users['project_manager']).action_nc_start()
        self.assertEqual((contract.original_amount, budget.amount_total,
                          contract.original_amount - budget.amount_total), (10000, 7000, 3000))
        self.step('1-5', 'contract 10000, budget 7000, planned margin 3000', contract)

        # 6-11: plan, request, order, receipt, transfer, consumption
        request = self.env[M % 'material.request'].with_user(self.users['procurement']).create(
            {'project_id': self.project.id})
        request.action_from_plan()
        self.assertEqual(request.line_ids.quantity, 200)
        self.approve(request, 'procurement')
        request.line_ids.vendor_id = self.sub.id
        request.action_create_rfq()
        order = request.with_env(self.env).line_ids.allocation_ids._purchase_lines().order_id
        order.order_line.price_unit = 10
        order.button_confirm()
        order.picking_ids.move_ids.quantity = 200
        order.picking_ids.move_ids.picked = True
        order.picking_ids.button_validate()
        self.stock_move('transfer', 120)
        used = self.stock_move('consume', 100)
        store = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1).lot_stock_id
        on_hand = [self.cement.with_context(location=place.id).qty_available
                   for place in (store, self.project._nc_site_location())]
        self.assertEqual((on_hand, used.sudo().line_ids.value, summary()['actual']), ([80, 20], 1000, 1000))
        self.step('6-11', 'store 80, site 20, consumption 1000', used)

        # 12-15: the subcontract, one measurement, both certificates
        sub = self._make_contract([('A', 100, 25, 0, self.item(contract))], 'subcontract',
                                  owner_contract_id=contract.id,
                                  retention_percent=5, advance_amount=100, advance_recovery_percent=10, tax_ids=False)
        for side, amount in ((contract, 500), (sub, 100)):
            self.invoice(self.certify(side, kind='advance', claim_amount=amount, date='2026-01-15'), pay=True)
        self.measure(contract, 50, subcontract=sub)
        owner_1 = self.certify(contract, 30, date='2026-03-31')
        owner_2 = self.certify(contract, 20, date='2026-04-30')
        sub_1 = self.certify(sub, 40, date='2026-04-30')
        self.assertEqual((owner_1.gross_amount, owner_2.gross_amount, contract.certified_amount, sub_1.gross_amount),
                         (3000, 2000, 5000, 1000))
        share = self.item(sub)
        self.assertEqual(share.accepted_qty - share.certified_qty, 10)
        self.step('12-15', 'owner 3000 + 2000, subcontractor 1000, 10 units waiting', sub)

        # 16-21: retention, advances, invoices and payments
        self.assertEqual((owner_1.net_amount + owner_2.net_amount, sub_1.net_amount), (4250, 850))
        for certificate in (owner_1, owner_2, sub_1):
            self.invoice(certificate, pay=True)
        self.assertEqual((contract.retention_balance, sub.retention_balance, contract.advance_balance,
                          sub.advance_balance), (250, 50, 0, 0))
        self.step('16-21', 'net 4250 and 850, retention 250 and 50, advances 0')

        # 22-25: other cost, a variation, the position
        self.spend(500, '2026-05-05')
        variation = self.env[M % 'variation'].with_user(self.users['surveyor']).create({
            'title': 'Ten more', 'contract_id': contract.id, 'effective_date': '2026-05-10',
            'line_ids': [Command.create({'item_id': self.item(contract).id, 'quantity_delta': 10})]})
        self.approve(variation)
        second = budget.browse(budget.action_new_version()['res_id'])
        second.action_from_estimate()
        self.approve(second, 'cost_controller')
        now = summary()
        self.assertEqual((contract.revised_amount, now['budget'], now['actual'], contract.remaining_amount,
                          now['revenue'], now['profit']),
                         (11000, 7700, 2500, 6000, 5000, 2500))
        self.step('22-25', 'revised 11000, budget 7700, actual 2500, remaining 6000, profit 2500', variation)

        # 26: the rest of the work, the retention, the last payments and the closing
        self.measure(contract, 50, subcontract=sub, date='2026-06-01')
        self.measure(contract, 10, date='2026-06-01')
        self.invoice(self.certify(contract, 60, date='2026-06-30'), pay=True)
        self.invoice(self.certify(sub, 60, date='2026-06-30'), pay=True)
        self.spend(3700, '2026-06-20')
        now = summary()
        self.assertEqual((now['actual'], now['revenue'], now['profit'], contract.remaining_amount),
                         (7700, 11000, 3300, 0))
        self.assertEqual((contract.retention_balance, sub.retention_balance), (550, 125))
        with self.assertRaises(UserError):
            contract.with_user(self.users['accountant']).action_close()
        for side, amount in ((contract, 550), (sub, 125)):
            self.invoice(self.certify(side, kind='retention', claim_amount=amount, date='2026-12-31'), pay=True)
        self.assertEqual((contract.retention_balance, sub.retention_balance, contract.paid_amount, sub.paid_amount),
                         (0, 0, 11000, 2500))
        self.assertEqual((summary()['actual'], summary()['revenue']), (7700, 11000),
                         'releasing retention is neither cost nor revenue')
        self.assertEqual((self.ledger('revenue'), self.ledger('retention_receivable'),
                          self.ledger('retention_payable'),
                          self.ledger('advance_received'), self.ledger('advance_paid'), self.ledger('custody')),
                         (-11000, 0, 0, 0, 0, 0))
        self.assertEqual(sum(self.env['account.payment'].search([('state', 'in', ('in_process', 'paid'))]).mapped(
            lambda p: p.amount if p.payment_type == 'inbound' else -p.amount)), 11000 - 2500 - 500 - 3700)
        for side in (sub, contract):
            side.with_user(self.users['accountant']).action_close()
        self.assertEqual((contract.state, sub.state), ('closed', 'closed'))
        self.step(26,
                  'cost 7700, revenue 11000, profit 3300, retention 0, received 11000, paid to the subcontractor 2500',
                  contract)
