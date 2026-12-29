# -*- coding: utf-8 -*-
"""The measurement sheet, corrections, one invoice for several certificates, the end of the work, the advance ledger,
who sees a contract, and the dashboard."""
from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestProgress(ConstructionCommon):

    def as_role(self, record, role):
        return record.with_user(self.users[role])

    # ------------------------------------------------------------------ the sheet
    def test_sheet(self):
        contract = self._make_contract([('A', 200, 10), ('B', 50, 4)], tax_ids=False)
        self.measure(contract, 50)
        sheet = self.env[M % 'measurement'].with_user(self.users['site_engineer']).create({
            'contract_id': contract.id, 'date': '2026-04-01'})
        sheet.action_load_items()
        self.assertEqual(sheet.line_ids.item_id.mapped('code'), ['A', 'B'])
        with Form(sheet) as form:
            with form.line_ids.edit(0) as line:
                line.percent = 10
                self.assertEqual(line.quantity, 20)
                line.quantity = 30
                self.assertEqual(line.percent, 15)
        line = sheet.line_ids[0]
        self.assertEqual((line.contract_qty, line.before_qty, line.quantity, line.cumulative_qty, line.remaining_qty,
                          line.cumulative_percent, line.allowed_qty), (200, 50, 30, 80, 120, 40, 150))
        priced = sheet.with_env(self.env)
        self.assertEqual((priced.before_amount, priced.amount_total, priced.cumulative_amount), (500, 300, 800))
        with self.assertRaises(AccessError):
            sheet.read(['amount_total'])
        sheet.action_submit()
        self.assertEqual(sheet.line_ids.item_id.code, 'A', 'an item left empty is not sent')
        self.as_role(sheet, 'project_manager').action_approve()
        self.measure(contract, 40)
        self.env.invalidate_all()
        self.assertEqual((line.before_qty, line.cumulative_qty), (50, 80), 'a signed sheet is not rewritten')

    def test_certificate_from_a_sheet(self):
        contract = self._make_contract([('A', 200, 10)], tax_ids=False)
        sheet = self.measure(contract, 50)
        action = self.as_role(sheet, 'surveyor').action_create_certificate()
        certificate = self.env[action['res_model']].browse(action['res_id'])
        self.assertEqual((certificate.state, certificate.line_ids.quantity), ('draft', 50))
        again = self.as_role(sheet, 'surveyor').action_create_certificate()
        self.assertEqual(again['res_id'], certificate.id, 'the one in preparation is used')
        self.approve(certificate)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.as_role(sheet, 'surveyor').action_create_certificate()

    def test_one_open(self):
        contract = self._make_contract([('A', 200, 10)], tax_ids=False)
        self.measure(contract, 5, approve=False)
        self.measure(contract, 5, approve=False)
        self.company.nc_construction_one_open = True
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.measure(contract, 5, approve=False)
        self.certify(contract, approve=False)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.certify(contract, approve=False)

    # ------------------------------------------------------------------ corrections
    def test_correct_a_measurement(self):
        contract = self._make_contract([('A', 200, 10)], tax_ids=False)
        self.measure(contract, 50)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.measure(contract, -10, approve=False)
        self.certify(contract, 45)
        Sheet = self.env[M % 'measurement'].with_user(self.users['site_engineer'])
        values = {'contract_id': contract.id, 'is_correction': True, 'note': 'Measured twice'}
        item = self.item(contract)
        wrong = Sheet.create({**values, 'line_ids': [Command.create({'item_id': item.id, 'quantity': -10})]})
        wrong.action_submit()
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.as_role(wrong, 'project_manager').line_ids.accepted_qty = 10
        with self.assertRaises(UserError), self.env.cr.savepoint():      # 45 are certified
            self.as_role(wrong, 'project_manager').action_approve()
        good = Sheet.create({**values, 'line_ids': [Command.create({'item_id': item.id, 'quantity': -5})]})
        good.action_submit()
        self.as_role(good, 'project_manager').action_approve()
        self.assertEqual(item.accepted_qty, 45)

    def test_correct_a_certificate(self):
        contract = self._make_contract([('A', 200, 10)], tax_ids=False)
        self.measure(contract, 80)
        self.certify(contract, 50, invoice=True)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.certify(contract, -10)
        item = self.item(contract)
        line = [Command.create({'item_id': item.id, 'quantity': -10, 'note': 'Counted twice'})]
        less = self.certify(contract, is_correction=True, line_ids=line)
        self.assertEqual((less.gross_amount, item.certified_qty, contract.certified_amount), (-100, 40, 400))
        credit = self.invoice(less)
        self.assertEqual((credit.move_type, credit.amount_total), ('out_refund', 100))
        too_much = [Command.create({'item_id': item.id, 'quantity': -41, 'note': 'x'})]
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.certify(contract, is_correction=True, line_ids=too_much)
        self.certify(contract, 40)
        self.assertEqual(item.certified_qty, 80, 'what was taken back can be certified again')

    def test_a_corrected_certificate_reversed(self):
        contract = self._make_contract([('A', 200, 10)], tax_ids=False)
        self.measure(contract, 80)
        self.certify(contract, 50)
        item = self.item(contract)
        less = self.certify(contract, is_correction=True, line_ids=[
            Command.create({'item_id': item.id, 'quantity': -10, 'note': 'Counted twice'})])
        action = self.as_role(less, 'accountant').action_reverse()
        self.approve(self.env[action['res_model']].browse(action['res_id']))
        self.assertEqual((item.certified_qty, contract.certified_amount), (50, 500))
        self.assertEqual(item._last_certified(), (10, 50))

    # ------------------------------------------------------------------ one invoice for several certificates
    def test_joint_invoice(self):
        tax = self._make_tax(5)
        contract = self._make_contract([('A', 200, 10)], tax_ids=[Command.set(tax.ids)], retention_percent=10)
        self.measure(contract, 100)
        first, second = self.certify(contract, 20), self.certify(contract, 60, date='2026-04-30')
        both = first + second
        self.as_role(both, 'accountant').action_create_joint_invoice()
        move = both.move_id
        self.assertEqual(len(move), 1)
        self.assertEqual(move.amount_total, sum(both.mapped('net_amount')))
        self.assertEqual(move.invoice_line_ids.filtered(lambda x: x.display_type == 'line_section').nc_certificate_id,
                         both)
        move.action_post()
        self.assertEqual(contract.invoiced_amount, move.amount_total)
        self.pay(move, amount=move.amount_total / 2)
        self.assertAlmostEqual(sum(both.mapped('paid_amount')), move.amount_total / 2)
        self.assertAlmostEqual(first.paid_amount * 3, second.paid_amount)
        self.assertAlmostEqual(sum(both.mapped('due_amount')), move.amount_residual)
        action = self.as_role(first, 'accountant').action_reverse()
        undo = self.approve(self.env[action['res_model']].browse(action['res_id']))
        credit = self.invoice(undo)
        self.assertEqual((credit.move_type, credit.amount_total), ('out_refund', first.net_amount))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.as_role(both, 'accountant').action_create_joint_invoice()

    def test_joint_invoice_refused(self):
        one = self._make_contract([('A', 200, 10)], tax_ids=False, advance_amount=500)
        two = self._make_contract([('A', 200, 10)], tax_ids=False)
        for contract in (one, two):
            self.measure(contract, 100)
        first, other = self.certify(one, 20), self.certify(two, 20)
        advance = self.certify(one, kind='advance', claim_amount=100)
        for pair in (first + other, first + advance):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                self.as_role(pair, 'accountant').action_create_joint_invoice()
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.as_role(first, 'surveyor').action_create_joint_invoice()

    def test_invoice_text(self):
        contract = self._make_contract([('A', 200, 10)], tax_ids=False)
        self.measure(contract, 100)
        first = self.invoice(self.certify(contract, 20))
        text = self.invoice(self.certify(contract, 30)).invoice_line_ids[0].name
        for part in ('15.00%', '25.00%', first.name):
            self.assertIn(part, text)
        self.company.nc_construction_invoice_progress = False
        self.assertNotIn('%', self.invoice(self.certify(contract, 30)).invoice_line_ids[0].name)

    # ------------------------------------------------------------------ the end of the work
    def test_final_account(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False, retention_percent=10)
        self.measure(contract, 60)
        with self.assertRaises(UserError), self.env.cr.savepoint():      # 20 accepted and left behind
            self.certify(contract, 40, is_final=True)
        final = self.certify(contract, 60, is_final=True)
        self.assertEqual(contract.state, 'completed')
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.measure(contract, 5)
        self.invoice(final)
        release = self.certify(contract, kind='retention', claim_amount=60)
        self.assertEqual((release.state, contract.retention_balance), ('approved', 0))
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.as_role(contract, 'surveyor').action_reopen()
        self.as_role(contract, 'manager').action_reopen()
        self.assertEqual(contract.state, 'approved')
        self.as_role(contract, 'manager').action_complete()
        self.assertEqual(contract.state, 'completed')

    def test_final_account_reversed(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False)
        self.measure(contract, 60)
        final = self.certify(contract, 60, is_final=True)
        action = self.as_role(final, 'accountant').action_reverse()
        self.approve(self.env[action['res_model']].browse(action['res_id']))
        self.assertEqual(contract.state, 'approved')

    # ------------------------------------------------------------------ advances
    def test_advance_ledger(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False, advance_amount=300,
                                       advance_recovery_percent=50)
        self.measure(contract, 100)
        one = self.certify(contract, kind='advance', claim_amount=100, date='2026-01-10')
        two = self.certify(contract, kind='advance', claim_amount=200, date='2026-01-20')
        by = self.certify(contract, 30)
        self.assertEqual(by.advance_amount, 150)
        self.assertEqual([(r['advance'], r['amount'], r['left']) for r in contract._advance_ledger()],
                         [(one, 100, 0), (two, 50, 150)])
        self.assertEqual((one.unrecovered_amount, two.recovered_amount, two.unrecovered_amount), (0, 50, 150))
        self.assertEqual(one.unrecovered_amount + two.unrecovered_amount, contract.advance_balance)
        rows = self.env[M % 'report'].with_user(self.users['admin']).run('advances', {})['rows']
        self.assertEqual(len(rows), 2)

    # ------------------------------------------------------------------ variations
    def test_kind_of_change(self):
        contract = self._make_contract([('A', 100, 10), ('B', 10, 1)], tax_ids=False)
        lines = [Command.create({'item_id': self.item(contract).id, 'quantity_delta': 20}),
                 Command.create({'item_id': self.item(contract, 'B').id, 'quantity_delta': -10})]
        change = self.env[M % 'variation'].with_user(self.users['surveyor']).create({
            'contract_id': contract.id, 'title': 'More of A', 'effective_date': '2026-02-01', 'line_ids': lines})
        expected = [('increase', 100, 120), ('omission', 10, 0)]
        self.assertEqual([(x.change_type, x.before_qty, x.after_qty) for x in change.line_ids], expected)
        self.approve(change)
        self.env.invalidate_all()
        self.assertEqual([(x.change_type, x.before_qty, x.after_qty) for x in change.line_ids], expected,
                         'the same once it is applied')

    # ------------------------------------------------------------------ who sees a contract
    def test_named_users(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False)
        sheet = self.measure(contract, 60)
        certificate = self.certify(contract, 60)
        contract.sudo().only_user_ids = self.users['surveyor']
        for record in (contract, contract.boq_id, contract.item_ids, sheet, sheet.line_ids, certificate,
                       certificate.line_ids, contract.approval_log_ids):
            self.assertTrue(self.as_role(record, 'surveyor').has_access('read'), record._name)
            self.assertFalse(self.as_role(record, 'reader').has_access('read'), record._name)
            self.assertTrue(self.as_role(record, 'project_manager').has_access('read'), record._name)
        rows = self.env[M % 'report'].with_user(self.users['reader'])
        self.assertNotIn(contract.partner_id.id, [p['id'] for p in rows.options()['partners']])
        for values in ({'only_user_ids': [Command.clear()]}, {'portal_partner_ids': [Command.set(self.sub.ids)]}):
            with self.assertRaises(AccessError):
                self.as_role(contract, 'surveyor').write(values)
        contract.sudo().only_user_ids = False
        self.assertTrue(self.as_role(contract, 'reader').has_access('read'))

    # ------------------------------------------------------------------ dashboard
    def test_dashboard(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False)
        self._make_contract([('A', 10, 10)], 'subcontract', tax_ids=False)
        self.measure(contract, 60)
        self.certify(contract, 30)
        Board = self.env[M % 'dashboard']
        full = Board.with_user(self.users['surveyor']).data({})
        self.assertEqual([(s['key'].split('-')[0], s['figures'][0]['value'], s['figures'][1]['value'])
                          for s in full['sides']], [('owner', 1000, 300), ('subcontract', 100, 0)])
        self.assertEqual(full['counts']['running'], 2)
        for queue in full['pending']:
            self.assertEqual(self.env[queue['model']].with_user(self.users['surveyor']).search_count(queue['domain']),
                             queue['count'])
        self.assertTrue(full['create'])
        plain = Board.with_user(self.users['site_engineer']).data({'side': 'owner', 'project': str(self.project.id)})
        self.assertEqual((plain['sides'], len(plain['rows']), plain['rows'][0]['money']), ([], 1, None))
        self.assertFalse(Board.with_user(self.users['reader']).data({})['create'])
        contract.sudo().only_user_ids = self.users['surveyor']
        self.assertEqual(Board.with_user(self.users['reader']).data({})['counts']['running'], 1)
        with self.assertRaises(AccessError):
            Board.with_user(self.env.ref('base.user_demo', False) or self.env['res.users'].create(
                {'name': 'Nobody', 'login': 'nc_constr_nobody'})).data({})

    def test_customer_of_another_company(self):
        other = self.env['res.company'].create({'name': 'NC Elsewhere'})
        stranger = self.env['res.partner'].create({'name': 'Not ours', 'company_id': other.id})
        with self.assertRaises(UserError):
            self.project.partner_id = stranger
            self.env.flush_all()
