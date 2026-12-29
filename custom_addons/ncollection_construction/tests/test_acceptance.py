# -*- coding: utf-8 -*-
"""The acceptance register, row by row, with its own figures. The number in a test's name is the row's.

Rows whose exact figures are already asserted elsewhere are not repeated here: docs/markdown/construction/matrix.csv
names the test of every row."""
import io
from datetime import timedelta

import openpyxl

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import M, ConstructionCommon
from .test_finance import TestFinance
from .test_import import TestImport
from .test_materials import TestMaterials

PDF = b'%PDF-1.4 synthetic'


def builders_only(cls):
    """Borrow the builders of a test class, not its tests: those already run where they are written."""
    for name in dir(cls):
        if name.startswith('test_') and name not in vars(cls) and callable(getattr(cls, name)):
            setattr(cls, name, None)
    return cls


class Register:
    """What several rows need."""

    def report(self, kind, role='admin', **filters):
        return self.env[M % 'report'].with_user(self.users[role]).run(
            kind, {'project_ids': self.project.ids, **filters})

    def rows(self, kind, role='admin', **filters):
        return [row['cells'] for row in self.report(kind, role, **filters)['rows']]

    def variation(self, contract, *lines, **values):
        return self.env[M % 'variation'].with_user(self.users['surveyor']).create({
            'title': 'Change', 'contract_id': contract.id, 'effective_date': '2026-04-01',
            'line_ids': [Command.create(line) for line in lines], **values})

    def both_sides(self, planned=100, price=1, share=None, **values):
        contract = self._make_contract([('A', planned, price)], title='Owner side', tax_ids=False, **values)
        sub = self._make_contract([('A', share or planned, price, 0, self.item(contract))], 'subcontract',
                                  owner_contract_id=contract.id, title='Sub side', tax_ids=False, **values)
        return contract, sub

    def attach(self, record, name, content=PDF):
        return self.env['ir.attachment'].create({
            'name': name, 'raw': content, 'res_model': record._name, 'res_id': record.id})


@tagged('post_install', '-at_install', 'nc_construction')
class TestAcceptanceContracts(Register, ConstructionCommon):

    def test_r001_project_card(self):
        kind = self.env[M % 'project.type'].search([], limit=1)
        project = self._make_project('Card', partner_id=self.owner.id, nc_type_id=kind.id, nc_location='Plot 7',
                                     nc_value=5000)
        self.env.flush_all()
        project.invalidate_recordset()
        self.assertEqual((project.partner_id, project.nc_type_id, project.nc_location, str(project.date_start),
                          str(project.date), project.nc_value),
                         (self.owner, kind, 'Plot 7', '2026-01-01', '2026-12-31', 5000))
        other = self.env['res.company'].create({'name': 'NC Elsewhere'})
        stranger = self.env['res.partner'].create({'name': 'Not ours', 'company_id': other.id})
        with self.assertRaises(UserError):
            project.partner_id = stranger
            self.env.flush_all()

    def test_r002_links_stay_in_the_project(self):
        neighbour = self._make_project('Neighbour')
        mine, _sub = self.both_sides()
        self.measure(mine, 10, subcontract=_sub)
        self.certify(mine, 10), self.certify(_sub, 10)
        theirs, sub = self.both_sides(project_id=neighbour.id)
        self.measure(theirs, 10, subcontract=sub)
        self.certify(theirs, 10), self.certify(sub, 10)
        here = self.project
        for name, count in (('contracts', 2), ('boqs', 2), ('certificates', 1), ('subcertificates', 1),
                            ('measurements', 1), ('materials', 0), ('expenses', 0), ('custodies', 0)):
            action = getattr(here, 'action_nc_%s' % name)()
            found = self.env[action['res_model']].search(action['domain'])
            self.assertEqual((len(found), found.project_id <= here), (count, True), name)

    def test_r004_weighted_progress(self):
        today = self.today()
        contract = self._make_contract([('A', 100, 1), ('B', 100, 1)], approve=False, tax_ids=False)
        lines = contract.sudo().boq_ids.line_ids
        lines.write({'date_start': today - timedelta(days=9), 'date_end': today + timedelta(days=10)})
        lines[0].weight, lines[1].weight = 60, 40
        self.approve(contract)
        self.measure(contract, 50)
        self.measure(contract, 25, 'B')
        self.project.invalidate_recordset()
        self.assertEqual((self.project.nc_progress_planned, self.project.nc_progress_actual,
                          self.project.nc_progress_gap), (50, 40, -10))
        plain = self._make_contract([('A', 1, 0)], title='No dates of its own').sudo().boq_id.line_ids
        self.project.write({'date_start': today - timedelta(days=9), 'date': today + timedelta(days=10)})
        self.assertEqual(plain._planned_share(), 50, 'then the dates of the project')

    def test_r007_value_and_budget(self):
        contract = self._make_contract([('A', 10, 50, 30)])
        budget = self.env[M % 'budget'].create({'contract_id': contract.id})
        budget.action_from_estimate()
        self.assertEqual((contract.revised_amount, contract.sudo().boq_id.cost_total, budget.amount_total),
                         (500, 300, 300))

    def test_r009_export_reads_back(self):
        contract = self._make_contract([('A', 10, 50), ('B', 4, 25)], approve=False)
        boq = contract.sudo().boq_ids
        title = self.env[M % 'boq.line'].create({'boq_id': boq.id, 'code': '1', 'name': 'أعمال', 'kind': 'main',
                                                 'sequence': 1})
        boq.line_ids.filtered(lambda x: x.kind == 'item').parent_id = title
        self.env['res.lang']._activate_lang('ar_001')
        boq = boq.with_context(lang='ar_001')
        data = self.env[M % 'workbook'].with_context(lang='ar_001')._document(boq._construction_payload())
        sheet = openpyxl.load_workbook(io.BytesIO(data)).worksheets[0]
        self.assertTrue(sheet.sheet_view.rightToLeft)
        found = {str(row[0]): row for row in sheet.iter_rows(values_only=True) if row[0] is not None}
        unit = self.unit.with_context(lang='ar_001').name
        for line in boq.line_ids.filtered(lambda x: x.kind == 'item'):
            row = found[line.code]
            self.assertEqual((row[1].strip(), row[2], row[3], row[4], row[5]),
                             (line.name, unit, line.quantity, line.unit_price, line.amount))
        self.assertEqual((found['1'][1], found['1'][5]), ('أعمال', 600))

    def test_r010_one_item_everywhere(self):
        contract, sub = self.both_sides()
        item = self.item(contract)
        self.measure(contract, 10, subcontract=sub)
        owner, other = self.certify(contract, 10), self.certify(sub, 10)
        product = self.env['product.product'].create({'name': 'NC Sand'})
        request = self.env[M % 'material.request'].create({'project_id': self.project.id, 'line_ids': [
            Command.create({'product_id': product.id, 'quantity': 1, 'item_id': item.id})]})
        spent = self.env[M % 'expense'].create({
            'title': 'x', 'project_id': self.project.id, 'funding': 'vendor', 'partner_id': self.sub.id,
            'line_ids': [Command.create({'name': 'x', 'kind': 'other', 'amount': 1, 'item_id': item.id})]})
        for name, record in (('certificates', owner), ('subcertificates', other), ('materials', request),
                             ('expenses', spent)):
            action = getattr(item, 'action_trace_%s' % name)()
            self.assertEqual(self.env[action['res_model']].search(action['domain']), record, name)

    def test_r016_r058_allocation_and_commitment(self):
        contract, sub = self.both_sides()
        self.measure(contract, 60, subcontract=sub)
        self.invoice(self.certify(sub, 60), pay=True)
        row = self.rows('subcontracts')[0]
        self.assertEqual((row[3], row[4], row[5]), (100, 60, 40))
        figures = self.env[M % 'cost']._summary(self.project)
        self.assertEqual((figures['committed'], figures['actual']), (40, 60), 'the payment itself is no cost')

    def test_r026_variation_stays_in_its_contract(self):
        contract = self._make_contract([('A', 10, 100)])
        other = self._make_contract([('A', 10, 100)], title='Other')
        with self.assertRaises(ValidationError):
            self.variation(contract, {'item_id': self.item(other).id, 'quantity_delta': 1})
        self.assertEqual((contract.revised_amount, other.revised_amount), (1000, 1000))

    def test_r027_no_step_is_skipped(self):
        contract = self._make_contract([('A', 10, 100)])
        change = self.variation(contract, {'item_id': self.item(contract).id, 'quantity_delta': 1})
        with self.assertRaises(UserError):
            change.with_user(self.users['manager']).action_approve()
        change.action_submit()
        with self.assertRaises(AccessError):
            change.with_user(self.users['approver']).action_approve()       # the engineering review comes first
        for vals in ({'state': 'approved'}, {'approval_step': 5}):
            with self.assertRaises(UserError):
                change.with_user(self.users['admin']).write(vals)
        change.with_user(self.users['project_manager']).action_approve()
        self.assertEqual((change.state, contract.revised_amount), ('submitted', 1000))
        change.with_user(self.users['approver']).action_approve()
        self.assertEqual((change.state, contract.revised_amount), ('approved', 1100))

    def test_r028_value_once(self):
        contract = self._make_contract([('A', 10, 100)])
        change = self.variation(contract, {'item_id': self.item(contract).id, 'quantity_delta': 1.5})
        omit = self.variation(contract, {'item_id': self.item(contract).id, 'quantity_delta': -0.5})
        self.approve(change)
        self.approve(omit)
        for _again in range(2):
            with self.assertRaises(UserError):
                change.with_user(self.users['manager']).action_approve()
        self.assertEqual((contract.original_amount, contract.revised_amount), (1000, 1100))

    def test_r029_r037_files_follow_their_document(self):
        contract = self._make_contract([('A', 10, 100)])
        change = self.variation(contract, {'item_id': self.item(contract).id, 'quantity_delta': 1})
        spent = self.env[M % 'expense'].create({
            'title': 'Receipt', 'project_id': self.project.id, 'funding': 'vendor', 'partner_id': self.sub.id,
            'line_ids': [Command.create({'name': 'x', 'kind': 'other', 'amount': 1})]})
        files = [self.attach(change, 'decision.pdf'), self.attach(change, 'table.xlsx', b'PK synthetic'),
                 self.attach(spent, 'receipt.png', b'\x89PNG synthetic')]
        self.approve(change)
        self.assertEqual(files[0].with_user(self.users['surveyor']).raw, PDF)
        outsider = self.users['storekeeper']
        self.project.nc_member_ids -= outsider
        self.env.invalidate_all()
        for file in files:
            with self.assertRaises(AccessError):
                file.with_user(outsider).read(['raw'])
        self.assertFalse(self.env['ir.attachment'].with_user(outsider).search([('id', 'in', [f.id for f in files])]))

    def test_r030_time_and_margin(self):
        contract = self._make_contract([('A', 10, 100, 60)], date_end='2026-12-28')
        change = self.variation(contract, {'item_id': self.item(contract).id, 'quantity_delta': 1}, extension_days=3)
        self.approve(change)
        sheet = contract.sudo()
        self.assertEqual((change.sudo().amount_delta, change.sudo().cost_delta,
                          change.sudo().amount_delta - change.sudo().cost_delta), (100, 60, 40))
        self.assertEqual((str(sheet.date_end), sheet.extension_days), ('2026-12-31', 3))

    def test_r051_deviation(self):
        contract = self._make_contract([('A', 11, 100)], tax_ids=False)
        self.env[M % 'budget'].with_user(self.users['cost_controller']).create({
            'contract_id': contract.id, 'line_ids': [Command.create({'name': 'All', 'kind': 'other', 'amount': 700})]})
        self.approve(self.env[M % 'budget'].search([('contract_id', '=', contract.id)]), 'cost_controller')
        spent = self.env[M % 'expense'].with_user(self.users['site_engineer']).create({
            'title': 'x', 'project_id': self.project.id, 'funding': 'vendor', 'partner_id': self.sub.id,
            'date': '2026-03-01', 'line_ids': [Command.create({'name': 'x', 'kind': 'other', 'amount': 750})]})
        self.approve(spent, 'site_engineer')
        spent.sudo().move_id.action_post()
        row = self.rows('comparison')[0]
        self.assertEqual((row[1], row[3], row[2], row[4], row[5]), (1100, 750, 700, 350, 50))
        self.assertTrue([a for a in self.report('overview')['alerts'] if a['level'] == 'danger'])

    def test_r054_dashboard(self):
        contract = self._make_contract([('A', 90, 10)], tax_ids=False)
        self.approve(self.variation(contract, {'item_id': self.item(contract).id, 'quantity_delta': 10}))
        self.variation(contract, {'item_id': self.item(contract).id, 'quantity_delta': 50})        # a draft
        self.measure(contract, 40)
        cards = {k['label']: k['value'] for k in self.report('overview')['kpis']}
        self.assertEqual((cards['Approved variations'], cards['Contracts, revised']), (100, 1000))
        self.assertEqual(self.rows('overview')[0][4], 40)
        self.assertEqual(self.rows('progress')[0][4], 60)
        self.assertEqual(sum(row[4] for row in self.rows('variations')), 100)

    def test_r056_customer_and_project_in_the_books(self):
        self.project.partner_id = self.owner
        with self.assertRaises(ValidationError):
            self._make_contract([('A', 1, 1)], partner_id=self.sub.id, title='Not the customer')
        contract = self._make_contract([('A', 10, 10)], tax_ids=False)
        self.measure(contract, 10)
        move = self.invoice(self.certify(contract, 10))
        line = move.invoice_line_ids.filtered(lambda x: x.account_id == self.accounts['revenue'])
        self.assertEqual((move.partner_id, line.analytic_distribution),
                         (self.owner, {str(self.project.account_id.id): 100}))

    def test_b001_concrete_rate(self):
        contract = self._make_contract([('A', 1, 0)], approve=False)
        line = contract.sudo().boq_ids.line_ids
        line.resource_ids = [Command.create({'kind': kind, 'name': kind, 'factor': 1, 'unit_cost': cost})
                             for kind, cost in (('material', 50), ('labor', 20), ('equipment', 10),
                                                ('subcontract', 5), ('indirect', 5))]
        line.write({'pricing': 'margin', 'pricing_percent': 10})
        self.assertEqual((line.unit_cost, line.unit_price), (90, 100))

    def test_b002_two_budgets(self):
        contract = self._make_contract([('A', 1, 1000)])
        Budget = self.env[M % 'budget'].with_user(self.users['cost_controller'])
        first = Budget.create({'contract_id': contract.id, 'line_ids': [
            Command.create({'name': 'All', 'kind': 'other', 'amount': 900})]})
        self.approve(first, 'cost_controller')
        second = Budget.browse(first.action_new_version()['res_id'])
        second.line_ids.amount = 950
        self.approve(second, 'cost_controller')
        self.assertEqual((first.amount_total, second.amount_total, second.previous_id, second.difference),
                         (900, 950, first, 50))


@tagged('post_install', '-at_install', 'nc_construction')
class TestAcceptanceCertificates(Register, ConstructionCommon):

    def test_r011_two_items_brought_in(self):
        contract = self._make_contract([('A', 10, 100), ('B', 5, 20)])
        self.measure(contract, 4)
        self.measure(contract, 2, 'B')
        doc = self.certify(contract, approve=False)
        doc.with_user(self.users['surveyor']).action_load_available()
        self.assertEqual([(x.item_id.code, x.uom_id, x.unit_price, x.quantity) for x in doc.line_ids],
                         [('A', self.unit, 100, 4), ('B', self.unit, 20, 2)])

    def test_r012_period_after_period(self):
        contract = self._make_contract([('A', 100, 10)])
        self.measure(contract, 50)
        self.certify(contract, 30)
        line = self.certify(contract, 20, date='2026-04-30').line_ids
        self.assertEqual((line.previous_qty, line.quantity, line.cumulative_qty, line.remaining_qty), (30, 20, 50, 50))

    def test_r015_print_and_workbook_agree(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False)
        self.measure(contract, 40)
        doc = self.certify(contract, 40)
        self.measure(contract, 10)
        self.certify(contract, 10, date='2026-04-30')           # what comes later does not rewrite the first
        payload = doc.sudo()._construction_payload()
        meta = dict(payload['meta'])
        shown = doc.currency_id.format
        self.assertEqual((meta['Contract value'], meta['Certified to date'], meta['Not certified yet']),
                         (shown(1000), shown(400), shown(600)))
        row = payload['sections'][0]['rows'][0]
        # contract, before, this period, to date, to date %, left, price, value
        self.assertEqual(tuple(row[3:]), (100, 0, 40, 40, 40, 60, 10, 400))
        report = doc._nc_print_report()
        html = report._render_qweb_html(report.report_name, doc.ids)[0].decode()
        sheet = openpyxl.load_workbook(io.BytesIO(self.env[M % 'workbook']._document(payload))).worksheets[0]
        cells = [c for r in sheet.iter_rows(values_only=True) for c in r if c is not None]
        for text in (shown(400), shown(600)):
            self.assertIn(text, cells)
        self.assertIn('400.00', html)
        self.assertIn('600.00', html)
        self.assertIn(400, cells)

    def test_r018_percent_equals_quantity(self):
        owner = self._make_contract([('A', 160, 10)], tax_ids=False)
        item = self.item(owner)
        nets = []
        for by, line in (('percent', {'percent': 25}), ('quantity', {'quantity': 20})):
            sub = self._make_contract([('A', 80, 5, 0, item)], 'subcontract', owner_contract_id=owner.id, title=by,
                                      certify_by=by, retention_percent=5, tax_ids=False)
            self.measure(owner, 20, subcontract=sub)
            doc = self.certify(sub, approve=False)
            doc.line_ids = [Command.create({'item_id': self.item(sub).id, **line})]
            self.approve(doc)
            nets.append(doc.net_amount)
            with self.assertRaises(UserError):
                self.certify(sub, 1)            # the same work is not certified a second time
        self.assertEqual(nets, [95, 95])

    def test_r019_both_sides_compared(self):
        contract, sub = self.both_sides()
        self.measure(contract, 60, subcontract=sub)
        self.measure(contract, 20)
        self.certify(contract, 80)
        move = self.invoice(self.certify(sub, 60))
        self.pay(move, 40)
        row = self.rows('parties')[0]
        self.assertEqual((row[4], row[6], row[7]), (80, 60, 20))
        row = self.rows('subcontracts')[0]
        self.assertEqual((row[5], row[7], row[8]), (40, 40, 20))

    def test_r052_each_side_its_own_balance(self):
        contract, sub = self.both_sides()
        self.measure(contract, 100, subcontract=sub)
        for side in (contract, sub):
            self.pay(self.invoice(self.certify(side, 100)), 70)
        data = self.report('certificates')
        self.assertEqual([row['cells'][7] for row in data['rows']], [30, 30])
        self.assertEqual([t['cells'][7] for t in data['totals']], [30, 30],
                         'what we are owed and what we owe are never one figure')

    def test_b003_advance_recovery_stops(self):
        contract = self._make_contract([('A', 100, 10)], advance_amount=100, advance_recovery_percent=10,
                                       tax_ids=False)
        self.invoice(self.certify(contract, kind='advance', claim_amount=100))
        self.measure(contract, 100)
        self.assertEqual(self.certify(contract, 80).advance_amount, 80)
        greedy = self.certify(contract, 20, approve=False, advance_amount=50)
        with self.assertRaises(UserError):
            self.approve(greedy)
        self.assertEqual(contract.advance_balance, 20)

    def test_b004_retention_release(self):
        contract = self._make_contract([('A', 100, 10)], retention_percent=5, tax_ids=False)
        self.measure(contract, 100)
        self.invoice(self.certify(contract, 100))
        self.invoice(self.certify(contract, kind='retention', claim_amount=30, date='2026-06-30'))
        with self.assertRaises(UserError):
            self.certify(contract, kind='retention', claim_amount=30, date='2026-06-30')
        self.assertEqual((contract.retention_balance, self.ledger('revenue'), self.ledger('retention_receivable')),
                         (20, -1000, 20))

    def test_b013_exchange_difference(self):
        currency = self.env['res.currency'].with_context(active_test=False).search([('name', '=', 'GBP')])
        currency.active = True
        self.env['res.currency.rate'].create([
            {'name': day, 'inverse_company_rate': rate, 'currency_id': currency.id, 'company_id': self.company.id}
            for day, rate in (('2026-01-01', 3), ('2026-04-15', 3.2))])
        contract = self._make_contract([('A', 10, 10)], currency_id=currency.id, tax_ids=False)
        self.measure(contract, 10)
        move = self.invoice(self.certify(contract, 10))
        self.assertEqual((move.amount_total, move.amount_total_signed), (100, 300))
        self.pay(move)
        gain = self.company.income_currency_exchange_account_id
        lines = self.env['account.move.line'].search([('account_id', '=', gain.id), ('parent_state', '=', 'posted')])
        self.assertAlmostEqual(-sum(lines.mapped('balance')), 20, 2)
        self.assertEqual(self.ledger('revenue'), -300, 'an exchange difference is not contract revenue')
        self.assertAlmostEqual(self.rows('cashflow')[0][1], 320, 2, 'cash is what the bank received')


@builders_only
@tagged('post_install', '-at_install', 'nc_construction')
class TestAcceptanceFinance(Register, TestFinance):
    def test_r005_contract_less_cost(self):
        self._make_contract([('A', 10, 100)], tax_ids=False)
        self.bill(600)
        row = self.rows('comparison')[0]
        self.assertEqual((row[1], row[3], row[4]), (1000, 600, 400))
        self.assertEqual(self.rows('profitability')[0][2], 0, 'nothing is earned yet, whatever the difference')
        self.assertIsNone(self.rows('profitability')[0][5], 'no revenue, no profit percentage')

    def test_a_percentage_of_nothing_is_blank(self):
        self._make_contract([('A', 10, 0)], tax_ids=False, approve=False)
        row = self.rows('contracts', status='draft')[0]
        self.assertEqual(row[6], 0, 'no price yet')
        self.assertIsNone(row[9], 'certified %')
        self.assertIsNone(self.rows('comparison')[0][8], 'margin %')

    def test_r036_split_by_kind(self):
        self.bill_lines = [{'name': 'Crew', 'kind': 'labor', 'amount': 60},
                           {'name': 'Truck', 'kind': 'transport', 'amount': 40}]
        doc = self.expense(0, funding='vendor', partner_id=self.sub.id, lines=self.bill_lines)
        doc.move_id.action_post()
        self.assertEqual(sorted((row[2], row[4]) for row in self.rows('costs')), [('Labour', 60), ('Transport', 40)])
        self.assertEqual(self.cost()['actual'], 100)
        self.assertEqual(doc.move_id.invoice_line_ids.mapped('analytic_distribution'),
                         [{str(self.project.account_id.id): 100}] * 2)

    def test_r039_over_the_plan(self):
        contract = self._make_contract([('A', 1, 1000)], tax_ids=False)
        budget = self.env[M % 'budget'].with_user(self.users['cost_controller']).create({
            'contract_id': contract.id, 'line_ids': [
                Command.create({'name': 'Transport', 'kind': 'transport', 'amount': 500})]})
        self.approve(budget, 'cost_controller')
        doc = self.bill(550)
        row = self.rows('costs')[0]
        self.assertEqual((row[3], row[4], row[5]), (500, 550, 50))
        lines = self.report('cost_lines')['rows']
        self.assertEqual([(x['open']['model'], x['open']['id']) for x in lines], [(doc._name, doc.id)])

    def test_r040_funding_is_not_cost(self):
        custody = self.custody(500)
        self.expense(200, custody_id=custody.id, funding='custody')
        request = self.env[M % 'payment.request'].with_user(self.users['site_engineer']).create({
            'kind': 'site', 'project_id': self.project.id, 'partner_id': self.holder.id, 'amount': 1,
            'custody_id': self.custody(1, pay=False).id, 'purpose': 'x'})
        self.approve(request, 'site_engineer')
        self.wizard(request, 'request', 1)
        self.assertEqual(self.cost()['actual'], 200)

    def test_r041_r045_two_holders(self):
        keeper = self.env['res.partner'].create({'name': 'NC Site Keeper'})
        one = self.custody(1000)
        two = self.custody(500, partner_id=keeper.id, holder_type='site', site='North')
        self.assertEqual((one.balance, two.balance), (1000, 500))
        far, self.project = self.project, self._make_project('Far site')
        self.custody(70)
        self.project = far
        self.assertEqual([r[9] for r in self.rows('custodies')], [1000, 500])
        rows = self.rows('custodies', partner_ids=keeper.ids)
        self.assertEqual([(r[3], r[9]) for r in rows], [('North', 500)])
        books = self.env['account.move.line'].search([
            ('account_id', '=', self.accounts['custody'].id), ('partner_id', '=', keeper.id),
            ('parent_state', '=', 'posted')])
        self.assertEqual(sum(books.mapped('balance')), 500)

    def test_r042_r053_settled_once(self):
        contract = self._make_contract([('A', 1, 1)])
        custody = self.custody(1000)
        doc = self.expense(0, custody_id=custody.id, funding='custody', lines=[
            {'name': 'Sand', 'kind': 'material', 'amount': 300, 'item_id': self.item(contract).id}])
        with self.assertRaises(UserError):
            doc.with_user(self.users['manager']).action_approve()
        self.assertEqual((custody.balance, self.ledger('custody')), (700, 700))
        self.assertEqual([r[9] for r in self.rows('custodies')], [700])
        self.assertEqual([(r[2], r[4]) for r in self.rows('costs')], [('Material', 300)])

    def test_r043_left_to_return(self):
        custody = self.custody(1000)
        self.expense(600, custody_id=custody.id, funding='custody')
        self.wizard(custody, 'return', 150)
        self.assertEqual(custody.balance, 250)
        with self.assertRaises(UserError):
            custody.with_user(self.users['accountant']).action_close()

    def test_r046_six_kinds(self):
        contract, sub = self.both_sides(advance_amount=10, advance_recovery_percent=10)
        self.measure(contract, 50, subcontract=sub)
        done, advance = self.certify(sub, 10), self.certify(sub, kind='advance', claim_amount=10)
        self.invoice(done), self.invoice(advance)
        bill, custody = self.bill(100), self.custody(50, pay=False)
        mine = self.expense(20, funding='vendor', partner_id=self.holder.id)
        mine.move_id.action_post()
        Request = self.env[M % 'payment.request'].with_user(self.users['procurement'])
        base = {'project_id': self.project.id, 'amount': 1, 'purpose': 'x'}
        for kind, partner, field, source in (
                ('supplier', self.sub, 'expense_id', bill), ('subcontract', self.sub, 'certificate_id', done),
                ('employee', self.holder, 'expense_id', mine), ('site', self.holder, 'custody_id', custody),
                ('advance', self.sub, 'certificate_id', advance), ('settlement', self.sub, 'expense_id', bill)):
            self.assertEqual(Request.create({**base, 'kind': kind, 'partner_id': partner.id,
                                             field: source.id}).state, 'draft', kind)
            with self.assertRaises(ValidationError):
                Request.create({**base, 'kind': kind, 'partner_id': self.owner.id, field: source.id})
            with self.assertRaises(ValidationError):
                Request.create({**base, 'kind': kind, 'partner_id': partner.id})

    def test_r048_b014_four_signatures_and_again(self):
        """Four people sign; the third one's refusal starts a second round and the first stays in the history."""
        request = self.request(self.bill(1000), 600, approve=False).with_user(self.users['procurement'])
        request.action_submit()
        steps = request._approval_steps()
        self.assertEqual(len(steps), 4)
        signed = self.users['procurement']
        for step in steps[:3]:
            user = next(u for u in self.users.values() if u not in signed and step.group_id in u.all_group_ids)
            signed |= user
            if step == steps[2]:
                request.with_user(user).action_reject('Too much')
            else:
                request.with_user(user).action_approve()
        self.assertEqual((request.state, request.approval_round), ('rejected', 1))
        request.amount = 500
        self.approve(request, 'procurement')
        logs = request.sudo().approval_log_ids
        self.assertEqual((request.state, request.approval_round), ('approved', 2))

        def users(number, decision):
            return logs.filtered(lambda x: x.round == number and x.decision == decision).user_id
        self.assertEqual([len(users(1, 'approved')), len(users(1, 'rejected')), len(users(2, 'approved'))], [2, 1, 4])
        with self.assertRaises(UserError):
            request.amount = 400

    def test_r050_never_more_than_the_rest(self):
        doc = self.bill(500)
        self.pay(doc.move_id, 300)
        with self.assertRaises(UserError):
            self.request(doc, 201)
        self.assertEqual(self.request(doc, 200).state, 'approved')

    def test_b009_forecast(self):
        contract, sub = self.both_sides(planned=600)
        self.measure(contract, 400, subcontract=sub)
        self.invoice(self.certify(sub, 400), pay=True)
        estimate = self.env[M % 'forecast'].with_user(self.users['cost_controller']).create({
            'project_id': self.project.id, 'date': '2026-03-31',
            'line_ids': [Command.create({'name': 'Rest', 'amount': 100})]})
        self.approve(estimate, 'cost_controller')
        row = self.rows('forecast')[0]
        self.assertEqual((row[2], row[3], row[4], row[5]), (400, 200, 100, 700))

    def test_b011_cash(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False)
        self.measure(contract, 100)
        self.pay(self.invoice(self.certify(contract, 70)))
        self.invoice(self.certify(contract, 30, date='2026-04-30'))         # 300, open
        self.pay(self.bill(400).move_id)
        row = self.rows('cashflow')[0]
        self.assertEqual((row[1], row[2], row[3]), (700, 400, 300))


@builders_only
@tagged('post_install', '-at_install', 'nc_construction')
class TestAcceptanceImport(Register, TestImport):
    def refused(self, kind, rows, role='surveyor', **values):
        batch = self.batch(kind, rows, role, **values)
        batch.action_check()
        with self.assertRaises(UserError):
            batch.action_import()
        return batch.error_ids.mapped('row')

    def test_r003_projects_and_contracts_once(self):
        projects = [['Reference', 'Name'], ['P1', 'First'], ['P2', 'Second']]
        contracts = [['Reference', 'Project', 'Party', 'Subject'], ['C1', 'P1', 'NC Test Owner', 'One'],
                     ['C2', 'P2', 'NC Test Owner', 'Two']]
        for _twice in range(2):
            self.load('projects', projects, 'manager')
            self.load('contracts', contracts, 'manager')
        self.assertEqual(self.env['project.project'].search_count([('name', 'in', ('First', 'Second'))]), 2)
        self.assertEqual(self.env[M % 'contract'].search_count([('reference', 'in', ('C1', 'C2'))]), 2)

    def test_r014_history_is_not_billed(self):
        contract = self._make_contract([('A', 100, 10)], reference='C-9', tax_ids=False)
        self.load('certified', [['Reference', 'Contract', 'Item code', 'Quantity', 'Date'],
                                ['H1', 'C-9', 'A', 30, '2025-12-31']], 'accountant')
        self.confirm(contract.certificate_ids)
        self.measure(contract, 10)
        doc = self.certify(contract, 10)
        self.assertEqual(doc.line_ids.cumulative_qty, 40)
        self.assertEqual(self.invoice(doc).amount_total, 100)
        self.assertEqual(len(contract.certificate_ids.move_id), 1)

    def test_r017_unknown_item(self):
        contract = self._make_contract([('A', 100, 10)], reference='C-9')
        head = ['Reference', 'Project', 'Party', 'Subject', 'Owner item code', 'Quantity', 'Price']
        code = self.project.nc_code
        rows = [head, ['S1', code, 'NC Test Subcontractor', 'Good', 'A', 10, 5],
                ['S2', code, 'NC Test Subcontractor', 'Bad', 'ZZ', 10, 5]]
        self.assertEqual(self.refused('subcontracts', rows, 'manager'), [3])
        self.assertFalse(self.env[M % 'contract'].search([('direction', '=', 'subcontract')]) - contract)

    def test_r022_two_products_one_code(self):
        self._make_contract([('A', 100, 10)], approve=False, reference='C-9')
        Product = self.env['product.product']
        Product.create([{'name': 'Cement 1', 'default_code': 'CEM'}, {'name': 'Cement 2', 'default_code': 'CEM'}])
        sand = Product.create({'name': 'Sand', 'default_code': 'SND'})
        head = ['Contract', 'Item code', 'Product', 'Per unit']
        self.assertEqual(self.refused('materials', [head, ['C-9', 'A', 'CEM', 3]]), [2])
        self.load('materials', [head, ['C-9', 'A', 'SND', 3]])
        resource = self.env[M % 'resource'].search([('product_id', '=', sand.id)])
        self.assertEqual(resource.factor, 3)

    def test_r034_a_check_twice(self):
        rows = [['Project', 'Plan code', 'Check code', 'Check']] + [
            [self.project.nc_code, 'ITP', code, 'Check %s' % code] for code in (1, 2, 3, 4, 5, 6, 7, 8, 9, 5)]
        self.assertEqual(self.refused('checklist', rows, 'quality'), [11])
        self.assertFalse(self.env[M % 'itp'].search([('project_id', '=', self.project.id)]))

    def test_r044_a_custody_already_in_the_books(self):
        move = self.env['account.move'].create({
            'journal_id': self.policy.journal_id.id, 'date': '2025-12-31', 'line_ids': [
                Command.create({'account_id': self.accounts['custody'].id, 'partner_id': self.holder.id,
                                'debit': 400}),
                Command.create({'account_id': self.accounts['retention_payable'].id, 'credit': 400})]})
        move.action_post()
        self.load('custodies', [['Reference', 'Project', 'Holder', 'Amount'],
                                ['K1', self.project.nc_code, 'NC Test Site Engineer', 400]], 'accountant')
        custody = self.env[M % 'custody'].search([('project_id', '=', self.project.id)])
        self.confirm(custody)
        self.assertEqual((custody.balance, self.ledger('custody'), len(custody.payment_ids)), (400, 400, 0))

    def test_r049_paid_and_open_requests(self):
        bills = self.env['account.move']
        for amount in (100, 200):
            bill = self.env['account.move'].create({
                'move_type': 'in_invoice', 'partner_id': self.sub.id, 'invoice_date': '2026-01-10',
                'ref': 'B%s' % amount, 'invoice_line_ids': [
                    Command.create({'name': 'x', 'quantity': 1, 'price_unit': amount, 'tax_ids': False})]})
            bill.action_post()
            bills |= bill
        self.pay(bills[0])
        self.load('payments', [['Reference', 'Project', 'Pay to', 'Amount', 'Purpose', 'Bill', 'Paid'],
                               ['R1', self.project.nc_code, 'NC Test Subcontractor', 100, 'Old', bills[0].name, 'yes'],
                               ['R2', self.project.nc_code, 'NC Test Subcontractor', 200, 'New', bills[1].name, '']],
                  'accountant')
        done, waiting = self.env[M % 'payment.request'].search([('project_id', '=', self.project.id)], order='amount')
        self.assertEqual((done.status, waiting.status, waiting.state), ('paid', 'open', 'draft'))
        with self.assertRaises(UserError):
            self.env[M % 'pay.wizard'].with_user(self.users['accountant']).create({
                'operation': 'request', 'request_id': done.id, 'amount': 100, 'journal_id': self.bank.id,
                'date': '2026-03-02'}).action_confirm()


@builders_only
@tagged('post_install', '-at_install', 'nc_construction')
class TestAcceptanceMaterials(Register, TestMaterials):
    def material(self, name, planned, factor=1, **values):
        """A project of its own with one contract item per material."""
        product = self.env['product.product'].create({'name': name, 'is_storable': True, 'standard_price': 10})
        contract = self._make_contract([('A', planned, 100)], approve=False, tax_ids=False, title=name).with_env(
            self.env)
        contract.boq_ids.line_ids.resource_ids = [Command.create({
            'kind': 'material', 'product_id': product.id, 'name': name, 'factor': factor, 'unit_cost': 10, **values})]
        self.approve(contract)
        return product, self.item(contract)

    def buy(self, product, item, quantity, receive=0):
        doc = self.env[M % 'material.request'].with_user(self.users['procurement']).create({
            'project_id': self.project.id, 'line_ids': [Command.create({
                'product_id': product.id, 'quantity': quantity, 'vendor_id': self.sub.id, 'item_id': item.id})]})
        self.approve(doc, 'procurement')
        doc.action_create_rfq()
        order = self.orders(doc.with_env(self.env))
        order.button_confirm()
        if receive:
            self.receive(order, receive)
        self.env.invalidate_all()
        return doc, order

    def stock(self, kind, product, item, quantity):
        doc = self.env[M % 'material.move'].with_user(self.users['storekeeper']).create({
            'project_id': self.project.id, 'kind': kind, 'date': '2026-03-15', 'line_ids': [Command.create({
                'product_id': product.id, 'item_id': item.id, 'quantity': quantity})]})
        self.approve(doc, 'storekeeper')
        self.env.invalidate_all()

    def entry(self, product):
        return next(r for r in self.env[M % 'material.plan']._rows(self.project) if r['product'] == product)

    def test_r021_need_in_the_product_unit(self):
        dozen = self.env.ref('uom.product_uom_dozen')
        product, _item = self.material('NC Blocks', 10, 0.25, uom_id=dozen.id)
        self.assertEqual(self.entry(product)['planned'], 30)
        product, _item = self.material('NC Bags', 10, 3)
        self.assertEqual(self.entry(product)['planned'], 30)

    def test_r023_cancelled_is_not_bought(self):
        product, item = self.material('NC Steel', 100)
        self.buy(product, item, 70)
        doc, order = self.buy(product, item, 10)
        order.button_cancel()
        self.env.invalidate_all()
        doc.with_user(self.users['manager']).action_cancel()
        self.env.invalidate_all()
        row = self.entry(product)
        self.assertEqual((row['ordered'], row['planned'] - row['ordered'], row['to_request']), (70, 30, 30))

    def test_r024_only_the_gap_is_requested(self):
        product, item = self.material('NC Pipe', 100)
        self.buy(product, item, 50, receive=50)
        self.stock('transfer', product, item, 50)
        self.stock('consume', product, item, 20)
        self.buy(product, item, 10)
        row = self.entry(product)
        self.assertEqual((row['used'], row['available'], row['inbound'], row['to_request']), (20, 30, 10, 40))
        contract = item.contract_id
        contract.sudo().state = 'closed'
        row = self.entry(product)
        self.assertEqual((row['planned'], row['to_request']), (100, 0), 'a closed contract buys nothing more')
        contract.sudo().state = 'approved'
        for expected in ([40], []):
            doc = self.env[M % 'material.request'].with_user(self.users['procurement']).create(
                {'project_id': self.project.id})
            doc.action_from_plan()
            lines = doc.line_ids.filtered(lambda x: x.product_id == product)
            self.assertEqual(lines.mapped('quantity'), expected)
            if expected:
                self.approve(doc, 'procurement')

    def test_r025_surplus_hides_no_shortage(self):
        many, first = self.material('NC Tiles', 20)
        few, second = self.material('NC Grout', 20)
        self.buy(many, first, 25, receive=25)
        self.buy(few, second, 12, receive=12)
        self.assertEqual((self.entry(many)['surplus'], self.entry(many)['shortage'],
                          self.entry(few)['surplus'], self.entry(few)['shortage']), (5, 0, 0, 8))

    def test_b005_subcontractor_deductions(self):
        product, item = self.material('NC Cable', 100)
        sub = self._make_contract([('A', 100, 10, 0, item)], 'subcontract', owner_contract_id=item.contract_id.id,
                                  tax_ids=False)
        self.buy(product, item, 5, receive=5)
        self.stock('transfer', product, item, 5)
        issue = self.env[M % 'material.move'].with_user(self.users['storekeeper']).create({
            'project_id': self.project.id, 'kind': 'consume', 'subcontract_id': sub.id, 'date': '2026-03-10',
            'line_ids': [Command.create({'product_id': product.id, 'item_id': item.id, 'quantity': 1})]})
        self.approve(issue, 'storekeeper')
        self.measure(item.contract_id, 20, subcontract=sub)
        material = {'name': 'Cable issued', 'kind': 'material', 'amount': 10,
                    'material_line_id': issue.sudo().line_ids.id}
        doc = self.certify(sub, 10, deduction_ids=[
            Command.create(material), Command.create({'name': 'Late', 'kind': 'penalty', 'amount': 5})])
        self.assertEqual((doc.gross_amount, doc.net_amount, doc.deduction_ids.material_line_id),
                         (100, 85, issue.sudo().line_ids))
        with self.assertRaises(UserError):
            self.certify(sub, 10, deduction_ids=[Command.create(material)])

    def test_b007_store_site_waste(self):
        product, item = self.material('NC Sand', 100)
        self.buy(product, item, 100, receive=100)
        for kind, quantity in (('transfer', 80), ('consume', 60), ('return', 10), ('waste', 5)):
            self.stock(kind, product, item, quantity)
        store = self.env['stock.warehouse'].search([('company_id', '=', self.company.id)], limit=1).lot_stock_id
        held = [product.with_context(location=place.id).qty_available
                for place in (self.project._nc_site_location(), store)]
        self.assertEqual((held, self.entry(product)['used']), ([5, 30], 65))


@tagged('post_install', '-at_install', 'nc_construction')
class TestAcceptanceQuality(Register, ConstructionCommon):

    def test_r032_r035_quality_board(self):
        contract = self._make_contract([('A', 100, 10)])
        task = self.env['project.task'].create({'name': 'Slab', 'project_id': self.project.id})
        phase = self.env['project.milestone'].create({'name': 'Phase', 'project_id': self.project.id})
        targets = [{'scope': 'item', 'item_id': self.item(contract).id}, {'scope': 'activity', 'task_id': task.id},
                   {'scope': 'phase', 'milestone_id': phase.id}, {'scope': 'item', 'item_id': self.item(contract).id}]
        docs = self.env[M % 'inspection']
        for target, result in zip(targets, ('pass', 'pass', 'pass', 'fail')):
            doc = self.env[M % 'inspection'].with_user(self.users['site_engineer']).create({
                'project_id': self.project.id, **target, 'check_ids': [
                    Command.create({'code': '1', 'name': 'Look', 'result': result,
                                    'note': 'Crack' if result == 'fail' else False})]})
            doc.with_user(self.users['quality']).action_decide()
            docs |= doc
        for field, record, expected in (('task_id', task, docs[1]), ('milestone_id', phase, docs[2]),
                                        ('item_id', self.item(contract), docs[0] | docs[3])):
            found = self.env[M % 'inspection'].search([(field, '=', record.id)])
            self.assertEqual(set(found.ids), set(expected.ids), field)
        self.env[M % 'ncr'].with_user(self.users['site_engineer']).with_context(
            **docs[3].action_open_ncr()['context']).create({})
        row = self.rows('quality')[0]
        self.assertEqual((row[1], row[2], row[3], row[4], row[5], row[6]), (4, 3, 1, 75, 1, 1))
