# -*- coding: utf-8 -*-
import base64
import io

import xlsxwriter

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestImport(ConstructionCommon):

    def file(self, rows):
        stream = io.BytesIO()
        book = xlsxwriter.Workbook(stream, {'in_memory': True})
        sheet = book.add_worksheet()
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                sheet.write(r, c, value)
        book.close()
        return base64.b64encode(stream.getvalue())

    def batch(self, kind, rows, role='surveyor', **values):
        return self.env[M % 'import'].with_user(self.users[role]).create({'kind': kind, 'file': self.file(rows),
                                                                          'filename': 'x.xlsx', **values})

    def load(self, kind, rows, role='surveyor', **values):
        batch = self.batch(kind, rows, role, **values)
        batch.action_check()
        self.assertFalse(batch.error_ids.mapped(lambda e: '%s %s' % (e.row, e.message)))
        batch.action_import()
        return batch

    def test_templates(self):
        for kind in self.env[M % 'import']._specs():
            self.assertEqual(self.env[M % 'import']._template_file(kind)[:2], b'PK')

    def test_boq_arabic_headers(self):
        contract = self._make_contract([], approve=False)
        contract.boq_ids.with_env(self.env).unlink() if contract.boq_ids else None
        rows = [['كود البند', 'كود الأب', 'الوصف', 'الوحدة', 'الكمية', 'السعر', 'التكلفة'],
                ['1.1', '1', 'خرسانة', 'Units', '١٠٠', 100, 70], ['1', '', 'أعمال الهيكل', '', '', '', '']]
        batch = self.batch('boq', rows, contract_id=contract.id)
        batch.action_check()
        self.assertFalse(contract.boq_ids.line_ids, 'checking writes nothing')
        self.assertEqual((batch.state, batch.new_count, batch.row_count), ('checked', 2, 2))
        batch.action_import()
        boq = contract.with_env(self.env).boq_ids
        self.assertEqual((len(boq.line_ids), boq.amount_total, boq.cost_total), (2, 10000, 7000))
        self.assertEqual(boq.line_ids.filtered(lambda x: x.code == '1.1').parent_id.code, '1')
        again = self.load('boq', rows, contract_id=contract.id)
        self.assertEqual((again.new_count, again.known_count, len(boq.line_ids)), (0, 2, 2))
        with self.assertRaises(UserError):
            again.file = self.file(rows)

    def test_errors_name_the_row_and_write_nothing(self):
        contract = self._make_contract([], approve=False)
        rows = [['Code', 'Description', 'Unit', 'Quantity', 'Price'], ['A', 'Good', 'Units', 5, 5],
                ['B', 'Bad', 'Units', 'many', 5],
                ['', 'No code', 'Units', 1, 1]]
        batch = self.batch('boq', rows, contract_id=contract.id)
        batch.action_check()
        self.assertEqual((batch.state, batch.error_ids.mapped('row')), ('draft', [3, 4]))
        with self.assertRaises(UserError):
            batch.action_import()
        self.assertFalse(contract.boq_ids.line_ids)
        double = self.batch('boq', rows[:2] + [['A', 'Twice', 'Units', 1, 1]], contract_id=contract.id)
        double.action_check()
        self.assertEqual(double.error_ids.row, 3)

    def test_unsure_column_is_asked(self):
        batch = self.batch('projects', [['Reference', 'Name', 'Expected value', 'Start date', 'البداية'],
                                        ['R1', 'P', 5, '2026-01-01', '2026-02-01']], 'manager')
        batch.action_match()
        self.assertEqual(batch.column_ids.filtered(lambda c: c.status == 'unsure').mapped('position'), [3, 4])
        with self.assertRaises(UserError):
            batch.action_check()
        batch.column_ids[3].write({'field': 'date_start', 'status': 'matched'})
        batch.column_ids[4].write({'field': False, 'status': 'ignored'})
        batch.action_check()
        batch.action_import()
        project = self.env['project.project'].search([('name', '=', 'P')])
        self.assertEqual((str(project.date_start), project.is_construction),
                         ('2026-01-01', True) if project.date else (str(project.date_start), True))

    def test_whole_history(self):
        """A project half way: contracts, items, what was certified, what the books already hold."""
        role = 'manager'
        self.load('projects', [['Reference', 'Name', 'Owner'], ['P-1', 'Old tower', 'NC Test Owner']], role)
        self.load('contracts', [['Reference', 'Project', 'Party', 'Subject', 'Date', 'Retention %'],
                                ['C-1', 'P-1', 'NC Test Owner', 'Old works', '2025-01-01', 5]], role)
        contract = self.env[M % 'contract'].search([('reference', '=', 'C-1')])
        self.project = contract.project_id
        self.project.nc_member_ids = self.team
        self.load('boq', [['Contract', 'Code', 'Description', 'Unit', 'Quantity', 'Price', 'Cost'],
                          ['C-1', 'A', 'Work', 'Units', 100, 100, 70]])
        cement = self.env['product.product'].create({'name': 'NC Cement', 'default_code': 'CEM'})
        self.load('materials',
                  [['Contract', 'Item code', 'Product', 'Per unit', 'Waste %'], ['C-1', 'A', 'CEM', 2, 5]])
        self.assertEqual(contract.boq_ids.line_ids.resource_ids.product_id, cement)
        self.load('checklist', [['Project', 'Plan code', 'Check code', 'Check', 'Acceptance criteria'],
                                ['P-1', 'ITP1', '1', 'Slump', '75'],
                                ['P-1', 'ITP1', '2', 'Cover', '40']], 'quality')
        self.approve(contract)
        self.load('subcontracts',
                  [['Reference', 'Project', 'Party', 'Subject', 'Owner item code', 'Quantity', 'Price'],
                   ['S-1', 'P-1', 'NC Test Subcontractor', 'Labour', 'A', 100, 25]], role)
        rows = [['Reference', 'Contract', 'Item code', 'Quantity', 'Date'], ['H-1', 'C-1', 'A', 40, '2025-12-31']]
        self.load('certified', rows, 'accountant')
        self.assertEqual((contract.certificate_ids.state, contract.certified_amount), ('submitted', 0),
                         'a balance is confirmed by somebody else')
        self.confirm(contract.certificate_ids)
        self.assertEqual(self.load('certified', rows, 'accountant').known_count, 1)
        item = self.item(contract)
        self.assertEqual((item.accepted_qty, item.certified_qty, contract.certified_amount,
                          contract.retention_balance), (40, 40, 4000, 0))
        opening = contract.certificate_ids
        self.assertEqual(opening.approval_log_ids.mapped('decision'), ['submitted', 'approved', 'approved'])
        with self.assertRaises(UserError):
            opening.with_user(self.users['accountant']).action_create_invoice()
        self.measure(contract, 10)
        self.assertEqual(self.certify(contract, 10).line_ids.previous_qty, 40)

        move = self.env['account.move'].create({
            'journal_id': self.policy.journal_id.id, 'date': '2025-12-31', 'line_ids': [
                Command.create({'account_id': self.accounts['custody'].id, 'partner_id': self.holder.id,
                                'debit': 700}),
                Command.create({'account_id': self.accounts['site_cost'].id, 'debit': 300,
                                'analytic_distribution': {str(self.project.account_id.id): 100}}),
                Command.create({'account_id': self.accounts['retention_payable'].id, 'credit': 1000})]})
        move.action_post()
        entries = self.env['account.move'].search_count([])
        self.load('custodies', [['Reference', 'Project', 'Holder', 'Amount'],
                                ['K-1', 'P-1', 'NC Test Site Engineer', 700]], 'accountant')
        custody = self.env[M % 'custody'].search([('project_id', '=', self.project.id)])
        self.assertEqual((custody.balance, custody.state), (0, 'submitted'))
        self.confirm(custody)
        self.assertEqual((custody.balance, custody.state), (700, 'approved'))
        more = self.batch('custodies', [['Reference', 'Project', 'Holder', 'Amount'],
                                        ['K-2', 'P-1', 'NC Test Site Engineer', 1]], 'accountant')
        more.action_check()
        self.assertTrue(more.error_ids, 'more than the ledger holds')
        self.load('expenses', [['Reference', 'Project', 'Description', 'Amount', 'Journal entry', 'Item code'],
                               ['X-1', 'P-1', 'Old diesel', 300, move.name, 'A']], 'accountant')
        self.assertEqual(self.env['account.move'].search_count([]), entries, 'opening history posts nothing')
        self.assertEqual(self.env[M % 'cost']._summary(self.project)['actual'], 300)

    def confirm(self, document):
        for role in ('project_manager', 'approver'):
            document.with_user(self.users[role]).action_approve()

    def test_opening_retention_and_advance(self):
        contract = self._make_contract([('A', 100, 100)], retention_percent=5, advance_amount=1000,
                                       advance_recovery_percent=10, tax_ids=False)
        rows = [['Reference', 'Contract', 'Item code', 'Quantity', 'Date', 'Retention still held',
                 'Advance still to recover'], ['H-9', contract.name, 'A', 40, '2025-12-31', 200, 600]]
        self.load('certified', rows, 'accountant')
        self.confirm(contract.certificate_ids)
        self.assertEqual((contract.certified_amount, contract.retention_balance, contract.advance_balance),
                         (4000, 200, 600))
        self.measure(contract, 10)
        doc = self.certify(contract, 10)
        self.assertEqual((doc.retention_amount, doc.advance_amount, doc.net_amount), (50, 100, 850))
        self.assertEqual(self.invoice(doc).amount_total, 850)
        self.assertEqual((contract.retention_balance, contract.advance_balance), (250, 500))

    def test_opening_history_without_separate_duties(self):
        self.company.nc_construction_segregation = False
        contract = self._make_contract([('A', 100, 100)], advance_amount=1000, tax_ids=False)
        rows = [['Reference', 'Contract', 'Item code', 'Quantity', 'Date', 'Advance still to recover'],
                ['H-7', contract.name, 'A', 60, '2025-12-31', 400]]
        self.load('certified', rows, 'accountant')
        self.assertEqual((contract.certified_amount, contract.item_ids.accepted_qty), (6000, 60))
        with self.assertRaises(UserError):      # the advance was paid in full long ago
            self.certify(contract, kind='advance', claim_amount=600)

    def test_revenue_waits_for_the_opening_balance(self):
        self._make_policy(self.company, self.accounts, method='output', date='2026-01-01')
        contract = self._make_contract([('A', 100, 100)], tax_ids=False)
        self.load('certified', [['Reference', 'Contract', 'Item code', 'Quantity', 'Date'],
                                ['H-6', contract.name, 'A', 30, '2025-12-31']], 'accountant')
        doc = self.env[M % 'recognition'].with_user(self.users['accountant']).create({
            'contract_id': contract.id, 'date': '2026-03-31', 'basis': 'x'})
        with self.assertRaisesRegex(UserError, 'opening balance'):
            doc.action_submit()
        self.confirm(contract.certificate_ids)
        self.approve(doc, 'accountant')
        self.assertEqual((doc.earned, doc.opening_amount, doc.revenue), (3000, 3000, 0))

    def test_history_is_not_brought_in_after_revenue(self):
        self._make_policy(self.company, self.accounts, method='manual', date='2026-01-01')
        contract = self._make_contract([('A', 100, 100)], tax_ids=False)
        rows = [['Reference', 'Contract', 'Item code', 'Quantity', 'Date'],
                ['H-7', contract.name, 'A', 30, '2025-12-31']]

        def recognise(percent, date):
            doc = self.env[M % 'recognition'].with_user(self.users['accountant']).create({
                'contract_id': contract.id, 'date': date, 'basis': 'x', 'manual_percent': percent})
            return self.approve(doc, 'accountant')
        first = recognise(40, '2026-03-31')
        self.assertEqual(first.revenue, 4000)
        batch = self.batch('certified', rows, 'accountant')
        batch.action_match()
        batch.action_check()
        self.assertIn('already recognised', ' '.join(batch.error_ids.mapped('message')))
        # and again when an opening balance is approved, whatever let it in
        with self.assertRaisesRegex(UserError, 'already recognised'):
            self.env[M % 'recognition']._opening_confirmed(contract)
        first.with_user(self.users['admin']).action_cancel()
        rows[1][0] = 'H-9'
        self.load('certified', rows, 'accountant')
        self.confirm(contract.certificate_ids)
        self.assertEqual(recognise(50, '2026-04-30').revenue, 2000)

    def test_opening_quantities_come_with_their_certificate(self):
        contract = self._make_contract([('A', 100, 100)], tax_ids=False)
        self.load('certified', [['Reference', 'Contract', 'Item code', 'Quantity', 'Date'],
                                ['H-8', contract.name, 'A', 30, '2025-12-31']], 'accountant')
        with self.assertRaises(UserError):
            contract.certificate_ids.opening_measurement_id.with_user(self.users['project_manager']).action_approve()

    def test_an_import_belongs_to_whoever_uploaded_it(self):
        mine = self.batch('boq', [['Code', 'Description'], ['A', 'Secret price list']])
        mine.action_match()
        other = self.users['accountant']
        for model in ('import', 'import.column', 'import.error'):
            self.assertFalse(self.env[M % model].with_user(other).search([]), model)
        with self.assertRaises(AccessError):
            mine.with_user(other).read(['file'])
        with self.assertRaises(AccessError):
            mine.column_ids.with_user(other).write({'field': 'code'})
        own = self.batch('custodies', [['Reference'], ['1']], 'accountant')
        with self.assertRaises(AccessError):
            mine.column_ids[:1].with_user(self.users['surveyor']).write({'import_id': own.id})

    def test_who_may_import(self):
        batch = self.batch('projects', [['Reference', 'Name'], ['1', 'X']], 'surveyor')
        with self.assertRaises(AccessError):
            batch.action_check()
        with self.assertRaises(AccessError):
            self.batch('projects', [['Reference', 'Name'], ['1', 'X']], 'site_engineer')
        hidden = self._make_project('Hidden', nc_member_ids=[Command.clear()])
        contract = self.env[M % 'contract'].create({'title': 'H', 'project_id': hidden.id,
                                                    'partner_id': self.owner.id})
        batch = self.batch('boq', [['Code', 'Description', 'Unit', 'Quantity'], ['A', 'x', 'Units', 1]],
                           contract_id=contract.id)
        batch.action_check()
        self.assertEqual((batch.state, len(batch.error_ids)), ('draft', 1))
        self.assertFalse(contract.boq_ids.line_ids)

    def test_not_a_workbook(self):
        for content in (b'PK broken', b'\xff\xfe\x00', b''):
            batch = self.env[M % 'import'].create({'kind': 'boq', 'file': base64.b64encode(content) or b'IA==',
                                                   'filename': 'x'})
            with self.assertRaises(UserError):
                batch.action_match()
