# -*- coding: utf-8 -*-
from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestFinance(ConstructionCommon):

    def custody(self, amount=1000, pay=True, **values):
        doc = self.env[M % 'custody'].with_user(self.users['site_engineer']).create({
            'project_id': self.project.id, 'partner_id': self.holder.id, 'amount': amount, 'purpose': 'Site cash',
            'date': '2026-03-01', **values})
        self.approve(doc, 'site_engineer')
        if pay:
            self.wizard(doc, 'disburse', amount)
        return doc.with_env(self.env)

    def wizard(self, doc, operation, amount):
        name = 'request_id' if operation == 'request' else 'custody_id'
        self.env[M % 'pay.wizard'].with_user(self.users['accountant']).create({
            'operation': operation, name: doc.id, 'amount': amount, 'journal_id': self.bank.id,
            'date': '2026-03-02'}).action_confirm()

    def expense(self, amount, approve=True, submit='site_engineer', **values):
        lines = values.pop('lines', [{'name': 'Diesel', 'kind': 'transport', 'amount': amount}])
        doc = self.env[M % 'expense'].with_user(self.users['site_engineer']).create({
            'title': 'Site purchase', 'project_id': self.project.id, 'date': '2026-03-05',
            'line_ids': [Command.create(line) for line in lines], **values})
        return self.approve(doc, submit).with_env(self.env) if approve else doc.with_env(self.env)

    def cost(self):
        return self.env[M % 'cost']._summary(self.project)

    # ------------------------------------------------------------------ custody
    def test_custody_cycle(self):
        custody = self.custody()
        self.assertEqual((custody.disbursed_amount, custody.balance, self.ledger('custody')), (1000, 1000, 1000))
        self.assertEqual(self.cost()['actual'], 0, 'a custody is not a cost')
        with self.assertRaises(UserError):
            self.wizard(custody, 'disburse', 1000)
        spent = self.expense(800, custody_id=custody.id, funding='custody')
        self.assertEqual((custody.spent_amount, custody.balance, self.ledger('custody'), self.ledger('site_cost')),
                         (800, 200, 200, 800))
        self.assertEqual(self.cost()['actual'], 800)
        with self.assertRaises(UserError):
            self.expense(201, custody_id=custody.id, funding='custody')
        with self.assertRaises(UserError):
            custody.with_user(self.users['accountant']).action_close()
        with self.assertRaises(UserError):
            self.wizard(custody, 'return', 201)
        self.wizard(custody, 'return', 200)
        self.assertEqual((custody.returned_amount, custody.balance, self.ledger('custody')), (200, 0, 0))
        lines = (custody.payment_ids.move_id | spent.move_id).line_ids.filtered(
            lambda x: x.account_id == self.accounts['custody'])
        self.assertTrue(all(lines.mapped('reconciled')))
        custody.with_user(self.users['accountant']).action_close()
        self.assertEqual(custody.state, 'closed')

    def test_cancelled_expense_gives_the_money_back(self):
        custody = self.custody()
        spent = self.expense(300, custody_id=custody.id, funding='custody')
        spent.with_user(self.users['accountant']).action_cancel()
        self.assertEqual((custody.balance, self.ledger('site_cost'), self.ledger('custody')), (1000, 0, 1000))
        self.assertTrue(spent.move_id.reversal_move_ids, 'a linked opposite entry, never a deletion')

    def test_late_custody(self):
        custody = self.custody(due_date='2026-01-01', date='2026-01-01')
        self.assertGreater(custody.overdue_days, 0)

    def test_expense_split_and_tax(self):
        contract = self._make_contract([('A', 1, 1), ('B', 1, 1)])
        tax = self._make_tax(10, 'purchase')
        custody = self.custody()
        doc = self.expense(0, custody_id=custody.id, funding='custody', lines=[
            {'name': 'Sand', 'kind': 'material', 'amount': 100, 'item_id': self.item(contract).id,
             'tax_ids': [Command.set(tax.ids)]},
            {'name': 'Crane', 'kind': 'equipment', 'amount': 50, 'item_id': self.item(contract, 'B').id}])
        self.assertEqual((doc.amount_untaxed, doc.amount_tax, doc.amount_total), (150, 10, 160))
        self.assertEqual((doc.move_id.state, sum(doc.move_id.line_ids.mapped('debit'))), ('posted', 160))
        self.assertEqual((custody.balance, self.cost()['actual']), (840, 150))

    def test_foreign_project_is_refused(self):
        other = self._make_project('Second site')
        custody = self.custody()
        with self.assertRaises(UserError):
            self.expense(10, project_id=other.id, custody_id=custody.id, funding='custody')
        with self.assertRaises(UserError):
            self.expense(10, approve=False, funding='custody')

    def test_same_receipt_twice(self):
        custody = self.custody()
        vals = dict(custody_id=custody.id, funding='custody', partner_id=self.sub.id, reference='R-77')
        self.expense(10, **vals)
        with self.assertRaises(Exception), self.cr.savepoint():
            self.expense(10, **vals)
            self.env.flush_all()

    # ------------------------------------------------------------------ payment requests
    def bill(self, amount=1000):
        doc = self.expense(amount, funding='vendor', partner_id=self.sub.id)
        doc.move_id.action_post()
        return doc

    def request(self, doc, amount, approve=True, **values):
        request = self.env[M % 'payment.request'].with_user(self.users['procurement']).create({
            'kind': 'supplier', 'project_id': self.project.id, 'partner_id': self.sub.id, 'expense_id': doc.id,
            'amount': amount,
            'purpose': 'Pay the bill', 'date': '2026-03-10', **values})
        return self.approve(request, 'procurement').with_env(self.env) if approve else request.with_env(self.env)

    def test_request_to_payment(self):
        doc = self.bill()
        first = self.request(doc, 600)
        self.assertEqual(first.approval_log_ids.mapped('decision').count('approved'), 4)
        with self.assertRaises(UserError):
            self.request(doc, 401)
        with self.assertRaises(UserError):
            first.with_user(self.users['procurement']).action_pay()
        self.wizard(first, 'request', 400)
        self.assertEqual((first.paid_amount, first.status, doc.move_id.amount_residual), (400, 'partial', 600))
        with self.assertRaises(UserError):
            self.wizard(first, 'request', 201)
        self.wizard(first, 'request', 200)
        self.assertEqual((first.status, doc.move_id.amount_residual), ('paid', 400))
        second = self.request(doc, 400)
        self.wizard(second, 'request', 400)
        self.assertIn(doc.move_id.payment_state, ('paid', 'in_payment'))
        with self.assertRaises(UserError):
            self.wizard(second, 'request', 1)

    def test_request_must_match_its_source(self):
        doc = self.bill()
        for values in ({'partner_id': self.owner.id}, {'project_id': self._make_project('Third site').id},
                       {'expense_id': False}):
            with self.assertRaises(UserError):
                self.request(doc, 10, approve=False, **values)

    def test_unposted_bill_is_not_paid(self):
        doc = self.expense(100, funding='vendor', partner_id=self.sub.id)
        with self.assertRaises(UserError):
            self.request(doc, 100)

    def test_custody_request(self):
        custody = self.custody(500, pay=False)
        request = self.env[M % 'payment.request'].with_user(self.users['site_engineer']).create({
            'kind': 'site', 'project_id': self.project.id, 'partner_id': self.holder.id, 'custody_id': custody.id,
            'amount': 500,
            'purpose': 'Hand over the cash'})
        self.approve(request, 'site_engineer')
        self.wizard(request, 'request', 500)
        self.assertEqual((custody.disbursed_amount, request.with_env(self.env).status), (500, 'paid'))

    def test_only_what_the_role_allows(self):
        custody = self.custody(pay=False)
        with self.assertRaises(AccessError):
            custody.with_user(self.users['site_engineer']).action_close()
        with self.assertRaises(UserError):
            custody.with_user(self.users['reader']).read(['amount'])
        for vals in ({'state': 'approved'}, {'payment_ids': [Command.clear()]}, {'is_opening': True}):
            with self.assertRaises(UserError):
                custody.with_user(self.users['site_engineer']).write(vals)
        with self.assertRaises(UserError):
            self.env[M % 'custody'].with_user(self.users['site_engineer']).create({
                'project_id': self.project.id, 'partner_id': self.holder.id, 'amount': 1, 'purpose': 'x',
                'is_opening': True})
        Custody = self.env[M % 'custody'].with_user(self.users['site_engineer'])
        sneaky = Custody.with_context(default_is_opening=True).create({
            'project_id': self.project.id, 'partner_id': self.holder.id, 'amount': 1, 'purpose': 'x'})
        self.assertFalse(sneaky.is_opening)

    # ------------------------------------------------------------------ cost
    def test_allocation_moves_cost_without_adding(self):
        other = self._make_project('Second site')
        salaries = self.env['account.move'].create({
            'journal_id': self.policy.journal_id.id, 'date': '2026-03-31', 'line_ids': [
                Command.create({'name': 'Payroll', 'account_id': self.accounts['site_cost'].id, 'debit': 1000}),
                Command.create({'name': 'Payable', 'account_id': self.accounts['retention_payable'].id,
                                'credit': 1000})]})
        salaries.action_post()
        source = salaries.line_ids.filtered('debit')
        doc = self.env[M % 'allocation'].with_user(self.users['accountant']).create({
            'source_line_id': source.id, 'basis': 'Hours', 'date': '2026-03-31', 'line_ids': [
                Command.create({'project_id': self.project.id, 'percent': 60, 'hours': 60}),
                Command.create({'project_id': other.id, 'percent': 40, 'hours': 40})]})
        self.approve(doc, 'accountant')
        Cost = self.env[M % 'cost']
        self.assertEqual((Cost._summary(self.project)['actual'], Cost._summary(other)['actual'],
                          self.ledger('site_cost')), (600, 400, 1000))
        again = self.env[M % 'allocation'].with_user(self.users['accountant']).create({
            'source_line_id': source.id, 'basis': 'Again',
            'line_ids': [Command.create({'project_id': other.id, 'amount': 1})]})
        with self.assertRaises(UserError):
            again.action_submit()
        doc.with_user(self.users['admin']).action_cancel()
        self.assertEqual((Cost._summary(self.project)['actual'], self.ledger('site_cost')), (0, 1000))

    def test_budget_versions(self):
        contract = self._make_contract([('A', 100, 100, 70)])
        Budget = self.env[M % 'budget'].with_user(self.users['cost_controller'])
        first = Budget.create({'contract_id': contract.id, 'date': '2026-01-05'})
        first.action_from_estimate()
        self.approve(first, 'cost_controller')
        self.assertEqual((first.version, first.amount_total, first.in_force), (1, 7000, True))
        second = Budget.browse(first.action_new_version()['res_id'])
        second.line_ids.amount = 7500
        self.approve(second, 'cost_controller')
        self.assertEqual((second.version, second.difference, second.in_force, first.in_force, first.amount_total),
                         (2, 500, True, False, 7000))
        with self.assertRaises(UserError):
            first.line_ids.amount = 1

    def test_committed_and_forecast(self):
        contract = self._make_contract([('A', 100, 100, 70)], tax_ids=False)
        sub = self._make_contract([('A', 100, 25, 0, self.item(contract))], 'subcontract',
                                  owner_contract_id=contract.id, tax_ids=False)
        self.measure(contract, 40, subcontract=sub)
        self.assertEqual((self.cost()['actual'], self.cost()['committed']), (0, 2500))
        self.invoice(self.certify(sub, 40))
        estimate = self.env[M % 'forecast'].with_user(self.users['cost_controller']).create({
            'project_id': self.project.id, 'date': '2026-03-31',
            'line_ids': [Command.create({'name': 'Finishes', 'amount': 700})]})
        self.approve(estimate, 'cost_controller')
        figures = self.cost()
        self.assertEqual((figures['actual'], figures['committed'], figures['estimate'], figures['forecast'],
                          figures['forecast_margin']),
                         (1000, 1500, 700, 3200, 6800))
