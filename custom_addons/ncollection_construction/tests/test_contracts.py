# -*- coding: utf-8 -*-
from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestContracts(ConstructionCommon):

    def test_project_basics(self):
        self.assertTrue(self.project.nc_code)
        self.assertTrue(self.project.account_id, 'a cost centre is made with the project')
        self.assertEqual(self.project.nc_stage, 'planning')
        with self.assertRaises(UserError):
            self.project.with_user(self.users['project_manager']).action_nc_start()
        self._make_contract([('A', 100, 100)])
        self.project.with_user(self.users['project_manager']).action_nc_start()
        self.assertEqual((self.project.nc_stage, str(self.project.nc_baseline_start)), ('execution', '2026-01-01'))
        self.project.date = '2027-06-30'
        self.assertEqual(str(self.project.nc_baseline_end), '2026-12-31', 'the baseline does not follow the plan')
        with self.assertRaises(UserError):
            self.project.with_user(self.users['project_manager']).nc_baseline_end = '2027-06-30'
        with self.assertRaises(UserError):
            self.project.with_user(self.users['project_manager']).action_nc_close()

    def test_only_a_manager_opens_a_project(self):
        with self.assertRaises(UserError):
            self.env['project.project'].with_user(self.users['project_manager']).create(
                {'name': 'X', 'is_construction': True})
        project = self.env['project.project'].with_user(self.users['manager']).with_context(
            default_nc_stage='closed').create({'name': 'X', 'is_construction': True})
        self.assertEqual(project.nc_stage, 'planning')

    def test_phase_activity_tree(self):
        phase = self.env['project.milestone'].create({'name': 'Structure', 'project_id': self.project.id})
        parent = self.env['project.task'].create({'name': 'Concrete', 'project_id': self.project.id,
                                                  'milestone_id': phase.id})
        child = self.env['project.task'].create({'name': 'Slab 1', 'project_id': self.project.id,
                                                 'parent_id': parent.id})
        self.assertEqual(child.parent_id, parent)
        with self.assertRaises(UserError):
            parent.parent_id = child

    def test_boq_tree_and_pricing(self):
        contract = self._make_contract([('A', 10, 100)], approve=False)
        boq = contract.boq_ids
        Line = self.env[M % 'boq.line']
        main = Line.create({'boq_id': boq.id, 'code': '1', 'name': 'Structure', 'kind': 'main'})
        title = Line.create({'boq_id': boq.id, 'code': '1.1', 'name': 'Concrete', 'kind': 'sub', 'parent_id': main.id})
        base = {'boq_id': boq.id, 'kind': 'item', 'parent_id': title.id, 'uom_id': self.unit.id, 'quantity': 2}
        markup = Line.create({**base, 'code': '1.1.1', 'name': 'Markup', 'manual_cost': 90, 'pricing': 'markup',
                              'pricing_percent': 10})
        margin = Line.create({**base, 'code': '1.1.2', 'name': 'Margin', 'manual_cost': 90, 'pricing': 'margin',
                              'pricing_percent': 10})
        self.assertEqual((markup.unit_price, margin.unit_price), (99, 100))
        self.assertEqual((main.amount, title.cost), (398, 360))
        self.assertEqual((boq.amount_total, boq.cost_total), (1398, 360), 'titles are not counted twice')
        with self.assertRaises(ValidationError):
            Line.create({**base, 'code': 'X', 'name': 'under an item', 'parent_id': markup.id})
        with self.assertRaises(UserError):
            main.parent_id = title
        with self.assertRaises(IntegrityError), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            Line.create({**base, 'code': '1.1.1', 'name': 'same code'})
            self.env.flush_all()

    def test_rate_analysis(self):
        contract = self._make_contract([('A', 10, 100)], approve=False)
        line = contract.with_env(self.env).boq_ids.line_ids
        line.resource_ids = [
            Command.create({'kind': 'material', 'name': 'Cement', 'uom_id': self.unit.id, 'factor': 2,
                            'waste_percent': 5, 'unit_cost': 10}),
            Command.create({'kind': 'labor', 'name': 'Crew', 'factor': 0.5, 'unit_cost': 40}),
            Command.create({'kind': 'equipment', 'name': 'Pump', 'factor': 0.1, 'unit_cost': 90})]
        self.assertEqual(line.unit_cost, 21 + 20 + 9)
        self.assertEqual(line.cost, 500)
        self.assertEqual(line.resource_ids[0]._needed_qty(), 21)

    def test_template_copies(self):
        contract = self._make_contract([('A', 10, 100, 60)], approve=False).with_env(self.env)
        contract.boq_ids.line_ids.resource_ids = [Command.create({'kind': 'labor', 'name': 'Crew', 'unit_cost': 60})]
        template = self.env[M % 'boq'].browse(contract.boq_ids.action_save_template()['res_id'])
        self.assertTrue(template.is_template)
        other = self._make_contract([], approve=False, title='Second')
        self.env[M % 'template.wizard'].create({'boq_id': other.boq_ids.id, 'template_id': template.id}).action_copy()
        copied = other.with_env(self.env).boq_ids.line_ids
        self.assertEqual((copied.code, copied.quantity, copied.unit_cost), ('A', 10, 60))
        copied.quantity = 99
        self.assertEqual(template.line_ids.quantity, 10, 'the template is not touched')

    def test_contract_freezes_on_approval(self):
        contract = self._make_contract([('A', 100, 100, 70)], retention_percent=5)
        self.assertEqual((contract.state, contract.original_amount), ('approved', 10000))
        self.assertEqual(contract.boq_id.revision, 0)
        surveyor = contract.with_user(self.users['surveyor'])
        for call in (lambda: surveyor.write({'retention_percent': 0}),
                     lambda: surveyor.boq_id.line_ids.write({'quantity': 1}),
                     lambda: surveyor.boq_id.line_ids.unlink(), lambda: surveyor.boq_id.write({'name': 'x'}),
                     lambda: surveyor.unlink()):
            with self.assertRaises(UserError):
                call()
        for vals in ({'state': 'draft'}, {'original_amount': 1}, {'boq_id': False}, {'name': 'mine'}):
            with self.assertRaises(UserError):
                surveyor.write(vals)

    def test_two_people_sign(self):
        contract = self._make_contract([('A', 1, 1)], approve=False)
        contract.action_submit()
        with self.assertRaises(AccessError):
            contract.action_approve()
        pm = contract.with_user(self.users['manager'])
        pm.action_approve()
        self.assertEqual(contract.state, 'submitted')
        with self.assertRaises(AccessError):        # holds the second role too, and already signed the first step
            pm.action_approve()
        self.assertTrue(contract.with_user(self.users['approver']).action_reject('Price is missing'))
        self.assertEqual(contract.state, 'rejected')
        self.assertEqual(contract.approval_log_ids.mapped('decision'), ['submitted', 'approved', 'rejected'])
        self.approve(contract)
        self.assertEqual(contract.approval_round, 2)

    def test_variation_makes_a_revision(self):
        contract = self._make_contract([('A', 100, 100, 70), ('B', 10, 10, 5)], date_end='2026-12-31')
        self.measure(contract, 30)
        self.certify(contract, 30)
        change = self.env[M % 'variation'].with_user(self.users['surveyor']).create({
            'title': 'More of A, new C', 'contract_id': contract.id, 'effective_date': '2026-04-01',
            'extension_days': 10,
            'consultant_reference': 'CI-1', 'line_ids': [
                Command.create({'item_id': self.item(contract).id, 'quantity_delta': 10}),
                Command.create({'item_id': self.item(contract, 'B').id, 'quantity_delta': -10}),
                Command.create({'kind': 'new', 'code': 'C', 'name': 'Extra', 'uom_id': self.unit.id,
                                'quantity_delta': 5,
                                'unit_price': 20, 'unit_cost': 12})]})
        self.assertEqual(change.with_env(self.env).amount_delta, 1000 - 100 + 100)
        before = contract.boq_id
        self.approve(change)
        self.assertEqual((contract.boq_id.revision, contract.boq_id.amount_total), (1, 11100))
        self.assertEqual((before.amount_total, before.state), (10100, 'approved'), 'the signed revision is unchanged')
        self.assertEqual((contract.original_amount, contract.variation_amount, contract.revised_amount),
                         (10100, 1000, 11100))
        self.assertEqual((str(contract.date_end), str(contract.original_end)), ('2027-01-10', '2026-12-31'))
        self.assertEqual(self.item(contract).planned_qty, 110)
        self.assertEqual(self.item(contract).certified_qty, 30, 'the item is the same record through the revisions')
        with self.assertRaises(UserError):
            change.sudo()._before_approved()
        omit = self.env[M % 'variation'].create({
            'title': 'Too much', 'contract_id': contract.id, 'effective_date': '2026-04-01',
            'line_ids': [Command.create({'item_id': self.item(contract).id, 'quantity_delta': -90})]})
        with self.assertRaises(UserError):
            self.approve(omit)

    def test_price_change_keeps_certified_value(self):
        """100 at 10; 30 certified, then 12 from April on, then 20 more: 30 x 10 + 20 x 12 = 540."""
        contract = self._make_contract([('A', 100, 10)])
        self.measure(contract, 50)
        self.certify(contract, 30, date='2026-03-31')
        self.approve(self.env[M % 'variation'].create({
            'title': 'New price', 'contract_id': contract.id, 'effective_date': '2026-04-01', 'line_ids': [
                Command.create({'item_id': self.item(contract).id, 'change_price': True, 'unit_price': 12})]}))
        self.certify(contract, 20, date='2026-04-30')
        self.assertEqual(contract.certified_amount, 540)
        self.assertEqual(contract.revised_amount, 1000 + 70 * 2)
        self.assertEqual(contract.remaining_amount, 600)

    def test_subcontract_allocation(self):
        contract = self._make_contract([('A', 100, 100)])
        item = self.item(contract)
        first = self._make_contract([('A', 60, 25, 0, item)], 'subcontract', owner_contract_id=contract.id)
        self.assertEqual(first.state, 'approved')
        with self.assertRaises(UserError):
            self._make_contract([('A', 50, 25, 0, item)], 'subcontract', owner_contract_id=contract.id,
                                title='Too much')
        self._make_contract([('A', 40, 26, 0, item)], 'subcontract', owner_contract_id=contract.id, title='The rest')

    def test_closing_needs_zero_balances(self):
        contract = self._make_contract([('A', 100, 100)], retention_percent=5, tax_ids=False)
        self.measure(contract, 100)
        doc = self.certify(contract, 100)
        dispute = self.env[M % 'dispute'].create({'name': 'Delay', 'contract_id': contract.id, 'amount': 10})
        accountant = contract.with_user(self.users['accountant'])
        with self.assertRaisesRegex(UserError, 'Delay'):
            accountant.action_close()
        with self.assertRaises(UserError):
            dispute.action_settle()
        dispute.resolution = 'Agreed at zero'
        dispute.action_settle()
        self.invoice(doc, pay=True)
        self.assertEqual((contract.retention_balance, contract.due_amount, contract.paid_amount), (500, 0, 9500))
        with self.assertRaises(UserError):
            accountant.action_close()
        release = self.certify(contract, kind='retention', claim_amount=500, date='2026-05-31')
        self.invoice(release, pay=True)
        accountant.action_close()
        self.assertEqual(contract.state, 'closed')

    def test_money_in_another_company_is_refused(self):
        other = self.env['res.company'].create({'name': 'NC Other Contracting'})
        self.env.user.company_ids += other
        project = self.env['project.project'].with_company(other).create({
            'name': 'Other', 'is_construction': True, 'company_id': other.id})
        contract = self._make_contract([('A', 10, 10)])
        with self.assertRaises(UserError):
            contract.sudo().project_id = project
        with self.assertRaises(UserError):
            self.project.company_id = other
