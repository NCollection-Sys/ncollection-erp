# -*- coding: utf-8 -*-
from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestCertificates(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contract = cls._make_contract([('A', 100, 100, 70)], tax_ids=False)
        cls.owner_item = cls.contract.sudo(False).with_env(cls.env).item_ids

    # ------------------------------------------------------------------ quantities
    def test_measured_is_not_accepted_is_not_certified(self):
        self.measure(self.contract, 50, accept=40)
        item = self.item(self.contract)
        self.assertEqual((item.measured_qty, item.accepted_qty, item.review_qty, item.certified_qty,
                          item.available_qty),
                         (50, 40, 10, 0, 40))
        with self.assertRaises(UserError):
            self.certify(self.contract, 41)
        first = self.certify(self.contract, 30, date='2026-03-31')
        second = self.certify(self.contract, 10, date='2026-04-30')
        line = second.line_ids
        self.assertEqual((line.previous_qty, line.quantity, line.cumulative_qty, line.remaining_qty), (30, 10, 40, 60))
        self.assertEqual((first.name.rsplit('/', 1)[1], second.name.rsplit('/', 1)[1]), ('IPC01', 'IPC02'))
        self.assertEqual(self.contract.certified_amount, 4000)
        with self.assertRaises(UserError):
            self.certify(self.contract, 1)

    def test_two_certificates_waiting_share_one_balance(self):
        self.measure(self.contract, 40)
        one, two = self.certify(self.contract, 30, approve=False), self.certify(self.contract, 30, approve=False)
        one.with_user(self.users['surveyor']).action_submit()
        two.with_user(self.users['surveyor']).action_submit()
        for user in ('project_manager', 'approver'):
            one.with_user(self.users[user]).action_approve()
        two.with_user(self.users['project_manager']).action_approve()
        with self.assertRaises(UserError):
            two.with_user(self.users['approver']).action_approve()

    def test_more_than_the_contract_needs_a_variation(self):
        self.measure(self.contract, 100)
        with self.assertRaises(UserError):
            self.measure(self.contract, 1)
        self.company.nc_construction_overrun = 5
        self.measure(self.contract, 5)
        self.certify(self.contract, 105)

    def test_percent(self):
        contract = self._make_contract([('A', 200, 10)], certify_by='percent', title='By percent', tax_ids=False)
        self.measure(contract, 50)
        doc = self.env[M % 'certificate'].with_user(self.users['surveyor']).create({
            'contract_id': contract.id, 'date': '2026-03-31',
            'line_ids': [Command.create({'item_id': self.item(contract).id, 'percent': 25})]})
        self.assertEqual((doc.line_ids.quantity, doc.gross_amount), (50, 500))

    def test_load_available(self):
        self.measure(self.contract, 40)
        doc = self.certify(self.contract, approve=False)
        doc.with_user(self.users['surveyor']).action_load_available()
        doc.with_user(self.users['surveyor']).action_load_available()
        self.assertEqual(doc.line_ids.mapped('quantity'), [40])

    # ------------------------------------------------------------------ money
    def test_tax_retention_deduction(self):
        """1000 of work, 5% kept, 20 deducted after tax, 10% tax on the work: 1030."""
        tax = self._make_tax(10)
        contract = self._make_contract([('A', 10, 100)], title='Taxed', retention_percent=5,
                                       tax_ids=[Command.set(tax.ids)])
        self.measure(contract, 10)
        doc = self.certify(contract, 10,
                           deduction_ids=[Command.create({'name': 'Late', 'kind': 'settlement', 'amount': 20})])
        self.assertEqual((doc.gross_amount, doc.retention_amount, doc.deduction_amount, doc.tax_amount,
                          doc.net_amount),
                         (1000, 50, 20, 100, 1030))
        move = self.invoice(doc)
        self.assertEqual((move.move_type, move.amount_total, move.amount_tax), ('out_invoice', 1030, 100))
        self.assertEqual((self.ledger('revenue'), self.ledger('retention_receivable'),
                          self.ledger('deduction_expense')),
                         (-1000, 50, 20))

    def test_tax_included_price(self):
        tax = self._make_tax(10, price_include_override='tax_included')
        contract = self._make_contract([('A', 10, 110)], title='Included', tax_ids=[Command.set(tax.ids)])
        self.measure(contract, 10)
        doc = self.certify(contract, 10)
        self.assertEqual((doc.tax_amount, doc.net_amount), (100, 1100))
        self.assertEqual(self.invoice(doc).amount_total, 1100)

    def test_tax_reducing_deduction(self):
        tax = self._make_tax(10)
        contract = self._make_contract([('A', 10, 100)], title='Taxed', tax_ids=[Command.set(tax.ids)])
        self.measure(contract, 10)
        doc = self.certify(contract, 10, deduction_ids=[
            Command.create({'name': 'Price reduction', 'amount': 100, 'reduces_tax': True})])
        self.assertEqual((doc.tax_amount, doc.net_amount), (90, 990))
        self.assertEqual(self.invoice(doc).amount_total, 990)

    def test_rounding_many_lines(self):
        tax = self._make_tax(5)
        for method in ('round_per_line', 'round_globally'):
            self.company.tax_calculation_rounding_method = method
            contract = self._make_contract([(str(i), 7, 3.33) for i in range(9)], title=method,
                                           tax_ids=[Command.set(tax.ids)],
                                           retention_percent=3.33)
            measurement = self.env[M % 'measurement'].with_user(self.users['site_engineer']).create({
                'contract_id': contract.id, 'date': '2026-03-01', 'line_ids': [
                    Command.create({'item_id': item.id, 'quantity': 2.35}) for item in contract.sudo().item_ids]})
            self.approve(measurement, 'site_engineer')
            doc = self.certify(contract, approve=False)
            doc.with_user(self.users['surveyor']).action_load_available()
            self.approve(doc)
            self.assertAlmostEqual(self.invoice(doc).amount_total, doc.net_amount, 2)

    def test_advance_and_retention_leave_revenue_alone(self):
        contract = self._make_contract([('A', 100, 100)], title='Advance', retention_percent=5, advance_amount=500,
                                       advance_recovery_percent=10, tax_ids=False)
        self.measure(contract, 50)
        with self.assertRaises(UserError):
            self.certify(contract, kind='advance', claim_amount=501)
        self.invoice(self.certify(contract, kind='advance', claim_amount=500), pay=True)
        self.assertEqual((contract.advance_balance, self.ledger('revenue'), self.ledger('advance_received')),
                         (500, 0, -500))
        doc = self.certify(contract, 30)
        self.assertEqual((doc.retention_amount, doc.advance_amount, doc.net_amount), (150, 300, 2550))
        self.invoice(doc, pay=True)
        last = self.certify(contract, 20, date='2026-04-30')
        self.assertEqual(last.advance_amount, 200, 'never more than what is left of the advance')
        self.invoice(last, pay=True)
        self.assertEqual((contract.advance_balance, contract.retention_balance), (0, 250))
        self.assertEqual((self.ledger('revenue'), self.ledger('advance_received'),
                          self.ledger('retention_receivable')), (-5000, 0, 250))
        self.assertEqual(contract.paid_amount, 500 + 4250)
        with self.assertRaises(UserError):
            self.certify(contract, kind='retention', claim_amount=251)
        self.invoice(self.certify(contract, kind='retention', claim_amount=250, date='2026-06-30'), pay=True)
        self.assertEqual((self.ledger('revenue'), self.ledger('retention_receivable'), contract.retention_balance),
                         (-5000, 0, 0))

    def test_subcontract_side(self):
        self.measure(self.contract, 1)
        sub = self._make_contract([('A', 100, 25, 0, self.owner_item)], 'subcontract',
                                  owner_contract_id=self.contract.id,
                                  retention_percent=5, tax_ids=False)
        self.measure(self.contract, 40, subcontract=sub)
        share = self.item(sub)
        self.assertEqual((share.accepted_qty, self.owner_item.accepted_qty), (40, 41),
                         'one measurement serves both sides')
        with self.assertRaises(UserError):
            self.certify(sub, 41)
        doc = self.certify(sub, 40)
        self.assertEqual((doc.gross_amount, doc.net_amount), (1000, 950))
        move = self.invoice(doc)
        self.assertEqual((move.move_type, move.partner_id, move.amount_total), ('in_invoice', self.sub, 950))
        self.assertEqual((self.ledger('subcontract'), self.ledger('retention_payable')), (1000, -50))
        self.assertEqual(self.owner_item.certified_qty, 0, 'the owner certificate draws on the same work separately')
        self.assertEqual(self.owner_item.available_qty, 41)

    def test_invoice_once(self):
        self.measure(self.contract, 40)
        draft = self.certify(self.contract, 40, approve=False)
        with self.assertRaises(UserError):
            draft.with_user(self.users['accountant']).action_create_invoice()
        self.approve(draft)
        with self.assertRaises(AccessError):
            draft.with_user(self.users['surveyor']).action_create_invoice()
        accountant = draft.with_user(self.users['accountant'])
        accountant.action_create_invoice()
        move = draft.move_id
        accountant.action_create_invoice()
        self.assertEqual(draft.move_id, move)
        self.assertEqual(self.env['account.move'].search_count([('invoice_origin', '=', draft.name)]), 1)
        with self.assertRaises(UserError):
            move.unlink()
        move.button_cancel()
        accountant.action_create_invoice()
        self.assertNotEqual(draft.move_id, move, 'a cancelled invoice is replaced by a new one')
        self.assertEqual(self.env[M % 'posting'].search_count([('res_id', '=', draft.id),
                                                               ('active_event', '=', True)]), 1)

    def test_reversal(self):
        self.measure(self.contract, 40)
        doc = self.certify(self.contract, 40)
        self.invoice(doc)
        with self.assertRaises(UserError):
            doc.with_user(self.users['manager']).action_cancel()
        new = doc.browse(doc.with_user(self.users['manager']).action_reverse()['res_id'])
        with self.assertRaises(UserError):
            doc.with_user(self.users['manager']).action_reverse()
        self.assertEqual((new.gross_amount, new.net_amount), (-4000, -4000))
        self.approve(new)
        self.assertEqual((doc.reversed_by_id, self.item(self.contract).available_qty), (new, 40))
        move = self.invoice(new)
        self.assertEqual((move.move_type, move.amount_total, move.reversed_entry_id),
                         ('out_refund', 4000, doc.move_id))
        self.assertEqual((self.ledger('revenue'), self.contract.certified_amount), (0, 0))
        self.certify(self.contract, 40, date='2026-05-31')

    def test_reverse_a_measurement(self):
        done = self.measure(self.contract, 40)
        self.certify(self.contract, 30)
        undo = done.browse(done.with_user(self.users['surveyor']).action_reverse()['res_id'])
        with self.assertRaises(UserError):
            self.approve(undo, 'surveyor')

    def test_retroactive_adjustment(self):
        self.measure(self.contract, 10)
        self.certify(self.contract, 10)
        doc = self.certify(self.contract, approve=False, date='2026-04-30')
        with self.assertRaises(UserError):
            doc.line_ids = [Command.create({'item_id': self.owner_item.id, 'is_adjustment': True,
                                            'manual_amount': 50})]
        doc.line_ids = [Command.create({'item_id': self.owner_item.id, 'is_adjustment': True, 'manual_amount': 50,
                                        'note': 'Price of March agreed in April'})]
        self.approve(doc)
        self.assertEqual((self.owner_item.certified_qty, self.contract.certified_amount), (10, 1050))
        self.assertEqual(self.invoice(doc).amount_total, 50)

    def test_foreign_currency(self):
        currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', 'GBP')])
        currency.active = True
        self.env['res.currency.rate'].create({'name': '2026-01-01', 'rate': 0.5, 'currency_id': currency.id,
                                              'company_id': self.company.id})
        contract = self._make_contract([('A', 10, 100)], title='GBP', currency_id=currency.id, retention_percent=5,
                                       tax_ids=False)
        self.measure(contract, 10)
        move = self.invoice(self.certify(contract, 10))
        self.assertEqual((move.currency_id, move.amount_total, move.amount_total_signed), (currency, 950, 1900))
        self.assertEqual((self.ledger('revenue'), self.ledger('retention_receivable')), (-2000, 100))

    def test_terms_do_not_depend_on_each_other(self):
        """Giving one term of a certificate leaves the others as the contract says."""
        tax = self._make_tax(10)
        contract = self._make_contract([('A', 10, 100)], title='Taxed', retention_percent=5,
                                       tax_ids=[Command.set(tax.ids)])
        self.assertEqual(self.certify(contract, approve=False, retention_percent=7).tax_ids, tax)
        self.assertEqual(self.certify(contract, approve=False, tax_ids=[Command.clear()]).retention_percent, 5)
        self.assertEqual((contract.boq_id.project_id, contract.boq_id.line_ids.project_id),
                         (self.project, self.project))

    def test_a_signed_certificate_does_not_move(self):
        self.measure(self.contract, 30)
        doc = self.certify(self.contract, 30)
        self.approve(self.env[M % 'variation'].create({
            'title': 'More', 'contract_id': self.contract.id, 'effective_date': '2026-04-01',
            'line_ids': [Command.create({'item_id': self.owner_item.id, 'quantity_delta': 10})]}))
        self.env.invalidate_all()
        self.assertEqual((self.owner_item.planned_qty, doc.line_ids.contract_qty, doc.line_ids.remaining_qty),
                         (110, 100, 70))

    def test_cost_to_cost_needs_an_estimate(self):
        self._make_policy(self.company, self.accounts, method='cost', date='2026-01-01')
        doc = self.env[M % 'recognition'].with_user(self.users['accountant']).create({
            'contract_id': self.contract.id, 'date': '2026-03-31', 'basis': 'Cost to cost'})
        with self.assertRaisesRegex(UserError, 'remaining cost'):
            doc.action_compute()

    def test_no_policy_no_posting(self):
        self.measure(self.contract, 10)
        doc = self.certify(self.contract, 10, date='2026-03-31')
        self.policy.sudo().effective_date = '2026-06-01'
        with self.assertRaisesRegex(UserError, 'accounting policy'):
            doc.with_user(self.users['accountant']).action_create_invoice()

    # ------------------------------------------------------------------ recognition
    def test_contract_asset_and_liability(self):
        """Earned 300, billed 250: an asset of 50. Then billed 380: a liability of 80 and no new revenue."""
        self._make_policy(self.company, self.accounts, method='manual', date='2026-01-01')
        contract = self._make_contract([('A', 1000, 1)], title='Over time', tax_ids=False)
        self.measure(contract, 380)
        self.invoice(self.certify(contract, 250, date='2026-03-31'))
        self.assertEqual((self.ledger('revenue'), self.ledger('contract_liability')), (0, -250),
                         'billing is not revenue here')

        def recognise(percent, date):
            doc = self.env[M % 'recognition'].with_user(self.users['accountant']).create({
                'contract_id': contract.id, 'date': date, 'manual_percent': percent, 'basis': 'Engineer report'})
            return self.approve(doc, 'accountant')
        first = recognise(30, '2026-03-31')
        self.assertEqual((first.earned, first.billed, first.asset_after, first.liability_after), (300, 250, 50, 0))
        self.assertEqual((self.ledger('revenue'), self.ledger('contract_asset'), self.ledger('contract_liability')),
                         (-300, 50, 0))
        self.invoice(self.certify(contract, 130, date='2026-04-30'))
        second = recognise(30, '2026-04-30')
        self.assertEqual((second.revenue, second.asset_after, second.liability_after), (0, 0, 80))
        self.assertEqual((self.ledger('revenue'), self.ledger('contract_asset'), self.ledger('contract_liability')),
                         (-300, 0, -80))
        with self.assertRaises(UserError):
            first.with_user(self.users['admin']).sudo(False)._before_cancel()
