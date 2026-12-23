# -*- coding: utf-8 -*-
"""Negative security tests for the security review of Owner directive four (HIGH 1, HIGH 2, MEDIUM). Synthetic data."""
from datetime import date

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import PayrollCase

FROZEN_ERRORS = UserError   # AccessError is a UserError; Odoo's assertRaises takes one class


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollSecurity(PayrollCase):

    def _run(self, name='Sec (test)'):
        run = self.env['hr.payslip.run'].create({'name': name, 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slips = self._slip(run=run) | self._slip(self.employee_b, run=run)
        return run, slips

    def _tamper_attempts(self, slip, user):
        """Every path a client has to change the figures: slip fields, lines, inputs, worked days, unlink, recompute,
        moving the slip out of the batch - as ``user``, through the same ORM calls JSON-RPC and import use."""
        S = slip.with_user(user)
        net = slip.line_ids.filtered(lambda ln: ln.code == 'NET')
        attempts = {
            'write net line': lambda: net.with_user(user).write({'amount': 999999.0}),
            'write line via one2many': lambda: S.write({'line_ids': [Command.update(net.id, {'amount': 1.0})]}),
            'create line': lambda: self.env['hr.payslip.line'].with_user(user).create({
                'slip_id': slip.id, 'name': 'X', 'code': 'X', 'category_id': net.category_id.id,
                'salary_rule_id': net.salary_rule_id.id, 'employee_id': slip.employee_id.id,
                'contract_id': slip.contract_id.id, 'amount': 5000.0}),
            'unlink line': lambda: net.with_user(user).unlink(),
            'create input': lambda: self.env['hr.payslip.input'].with_user(user).create({
                'payslip_id': slip.id, 'name': 'Bonus', 'code': 'BONUS', 'amount': 5000.0,
                'contract_id': slip.contract_id.id}),
            'change period': lambda: S.write({'date_to': date(2026, 12, 31)}),
            'change contract': lambda: S.write({'contract_id': self.employee_b.version_id.id}),
            'leave batch': lambda: S.write({'payslip_run_id': False}),
            'recompute': lambda: S.compute_sheet(),
            'unlink slip': lambda: S.unlink(),
            'forged context': lambda: net.with_user(user).with_context(
                nc_payroll_internal=True, without_compute_sheet=True, install_mode=True).write({'amount': 1.0}),
        }
        for label, attempt in attempts.items():
            with self.subTest(attempt=label, user=user.login), self.assertRaises(FROZEN_ERRORS, msg=label):
                with self.env.cr.savepoint():
                    attempt()

    # S1 (HIGH 1) once SUBMITTED, nobody - officer, either manager - changes the figures the approver will see
    def test_s1_submitted_batch_is_frozen(self):
        run, slips = self._run()
        before = slips.line_ids.mapped('total')
        run.with_user(self.payroll_manager).action_nc_submit()
        for user in (self.payroll_user, self.payroll_manager, self.payroll_manager2):
            self._tamper_attempts(slips[0], user)
        self.assertEqual(slips.line_ids.mapped('total'), before)

    # S2 (HIGH 1) once APPROVED the posted entry equals the approved figures (no edit between approval and posting)
    def test_s2_approved_figures_are_posted(self):
        run, slips = self._run()
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        self._tamper_attempts(slips[0], self.payroll_manager)
        approved_net = sum(slips.line_ids.filtered(lambda ln: ln.code == 'NET').mapped('total'))
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        payable = self.env['account.move.line'].search([('move_id', 'in', slips.move_id.ids),
                                                        ('account_id', '=', self.acc_payable.id)])
        self.assertAlmostEqual(sum(payable.mapped('credit')), approved_net, places=2)
        # and a confirmed slip is frozen too, and never goes straight back to draft
        self._tamper_attempts(slips[0], self.payroll_manager)
        with self.assertRaises(UserError):
            slips[0].with_user(self.payroll_manager).action_payslip_draft()

    # S3 (HIGH 1) the legitimate path still works: draft editing and recomputation BEFORE submission
    def test_s3_draft_stays_editable(self):
        run, slips = self._run()
        slip = slips[0].with_user(self.payroll_user)
        self.env['hr.payslip.input'].with_user(self.payroll_user).create({
            'payslip_id': slip.id, 'name': 'Correction', 'code': 'CORR', 'amount': 10.0,
            'contract_id': slip.contract_id.id})                        # the officer prepares an input
        slips[0].with_user(self.payroll_manager).compute_sheet()        # a manager computes (contract data)
        self.assertIn('CORR', slips[0].input_line_ids.mapped('code'))

    # S4 (HIGH 1) the correction workflow: reset by a manager (recorded), correct, and a NEW approval is required
    def test_s4_correction_needs_reapproval(self):
        run, slips = self._run()
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        with self.assertRaises(AccessError):
            run.with_user(self.payroll_user).draft_payslip_run()      # an officer cannot reopen an approved batch
        run.with_user(self.payroll_manager).draft_payslip_run()
        self.assertEqual(run.nc_approval_state, 'draft')
        history = ' '.join(run.message_ids.mapped('body'))
        self.assertIn(self.payroll_manager2.name, history, 'the earlier approver stays on record')
        slips[0].with_user(self.payroll_manager).compute_sheet()       # correction allowed again
        with self.assertRaises(UserError):
            slips[0].with_user(self.payroll_manager2).action_payslip_done()   # not approved any more
        run.with_user(self.payroll_manager).action_nc_submit()
        with self.assertRaises(AccessError):
            run.with_user(self.payroll_manager).action_nc_approve()    # still four eyes
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        with self.assertRaises(UserError):
            run.with_user(self.payroll_manager).draft_payslip_run()    # confirmed slips: cancel, never reset

    # S5 (HIGH 1) a single manager cannot confirm a salary alone outside a batch
    def test_s5_no_standalone_confirmation(self):
        slip = self._slip(self.employee_b)
        with self.assertRaises(UserError):
            slip.with_user(self.payroll_manager).action_payslip_done()

    # S6 (HIGH 2) only a payroll manager cancels; the entry is reversed (never deleted), linked and recorded
    def test_s6_cancel_manager_only_reversed_and_linked(self):
        run, slips = self._run()
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        slip = slips[0]
        move = slip.move_id
        for user in (self.payroll_user, self.plain):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                slip.with_user(user).action_payslip_cancel()
        self.assertEqual(slip.state, 'done')
        slip.with_user(self.payroll_manager).action_payslip_cancel()
        self.assertTrue(move.exists())
        self.assertEqual(move.state, 'posted')
        self.assertEqual(slip.nc_reversal_move_id.reversed_entry_id, move)
        self.assertEqual(slip.nc_reversal_move_id.state, 'posted')
        self.assertIn(move.name, ' '.join(slip.message_ids.mapped('body')))

    # S7 (HIGH 2) the lock date decides the reversal date: a locked period is reversed in the first open one
    def test_s7_cancel_respects_lock_date(self):
        run, slips = self._run()
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        move = slips[0].move_id
        self.company.sudo().fiscalyear_lock_date = move.date
        slips[0].with_user(self.payroll_manager).action_payslip_cancel()
        reversal = slips[0].nc_reversal_move_id
        self.assertGreater(reversal.date, move.date)
        self.assertEqual(reversal.state, 'posted')
        self.assertTrue(move.exists())

    # S8 (MEDIUM) an officer sees only the employees assigned to them: ORM, RPC search, export, the Payroll Register
    def test_s8_officer_salary_scope(self):
        outsider = self._employee('Outsider C', 20000.0, housing=8000.0)
        run, slips = self._run()
        hidden = self._slip(outsider)
        Line = self.env['hr.payslip.line'].with_user(self.payroll_user)
        Slip = self.env['hr.payslip'].with_user(self.payroll_user)
        self.assertNotIn(hidden, Slip.search([]))
        self.assertFalse(Line.search([('slip_id', '=', hidden.id)]))
        register = Line.read_group([], ['total:sum'], ['employee_id'])                 # the Payroll Register pivot
        self.assertNotIn(outsider.id, [g['employee_id'][0] for g in register if g['employee_id']])
        with self.assertRaises(AccessError):
            hidden.with_user(self.payroll_user).read(['line_ids'])
        with self.assertRaises(AccessError):
            hidden.line_ids.with_user(self.payroll_user).export_data(['total'])
        loan = self.env['ncollection.payroll.loan'].create({'employee_id': outsider.id, 'amount': 100.0,
                                                           'installment_count': 1})
        self.assertNotIn(loan, self.env['ncollection.payroll.loan'].with_user(self.payroll_user).search([]))
        # an officer is not an HR administrator (OCA implied it); allowances are manager / HR-manager only
        self.assertFalse(self.payroll_user.has_group('hr.group_hr_manager'))
        with self.assertRaises(AccessError):
            outsider.version_id.with_user(self.payroll_user).read(['nc_housing_allowance'])
        self.assertEqual(outsider.version_id.with_user(self.payroll_manager).nc_housing_allowance, 8000.0)
        # a manager sees all; granting the officer opens exactly that employee
        self.assertIn(hidden, self.env['hr.payslip'].with_user(self.payroll_manager).search([]))
        outsider.nc_payroll_officer_ids = [Command.link(self.payroll_user.id)]
        self.assertIn(hidden, Slip.search([]))
        # an officer cannot grant themselves an employee
        with self.assertRaises(AccessError):
            self.employee.with_user(self.payroll_user).write({'nc_payroll_officer_ids': [Command.link(1)]})
        # a plain employee reaches no payroll model at all
        for model in ('hr.payslip', 'hr.payslip.line', 'ncollection.payroll.loan'):
            with self.subTest(model=model), self.assertRaises(AccessError):
                self.env[model].with_user(self.plain).search([])

    # S9 (MEDIUM) another company's payroll is out of reach for a manager of this one
    def test_s9_multi_company(self):
        other = self.env['res.company'].create({'name': 'Other Co (test)'})
        emp = self.env['hr.employee'].with_company(other).create({'name': 'Other Emp', 'company_id': other.id})
        loan = self.env['ncollection.payroll.loan'].with_company(other).create(
            {'employee_id': emp.id, 'amount': 50.0, 'installment_count': 1, 'company_id': other.id})
        self.assertNotIn(loan, self.env['ncollection.payroll.loan'].with_user(self.payroll_manager).search([]))
        with self.assertRaises(AccessError):
            loan.with_user(self.payroll_manager).read(['amount'])

    # S11 an officer (also an HR officer) cannot open more salaries by editing departments, employees or their users
    def test_s11_officer_cannot_widen_the_scope(self):
        officer = self.payroll_user
        own = self.env['hr.employee'].create({'name': 'Officer Emp', 'user_id': officer.id})
        department = self.env['hr.department'].create({'name': 'Dept S11'})
        outsider = self._employee('Outsider S11', 7000.0)
        outsider.department_id = department
        slip = self._slip(outsider)
        as_officer = {
            'department manager': lambda: department.with_user(officer).write({'manager_id': own.id}),
            'employee user': lambda: outsider.with_user(officer).write({'user_id': officer.id}),
            'resource user': lambda: outsider.resource_id.with_user(officer).write({'user_id': officer.id}),
        }
        own.user_id = False                         # an employee can be linked to one user only
        for name, change in as_officer.items():
            if name == 'department manager':
                own.user_id = officer
            with self.subTest(change=name), self.assertRaises(AccessError), self.env.cr.savepoint():
                change()
            own.user_id = False
        own.user_id = officer
        mine = self.env['hr.department'].create({'name': 'Mine S11', 'manager_id': own.id})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            outsider.with_user(officer).write({'department_id': mine.id})
        # the employee's versions: a default, a template, a later date, the current version, an older one coming back
        Version = self.env['hr.version'].with_user(officer)
        Employee = self.env['hr.employee'].with_user(officer)
        template = self.env['hr.version'].create({'name': 'Template S11', 'department_id': mine.id})
        moved = self._employee('Moved S11', 7000.0)
        moved.version_id.write({'department_id': mine.id, 'date_version': date(2025, 1, 1)})
        older = moved.version_id
        newer = moved.create_version({'date_version': date(2025, 6, 1), 'department_id': department.id})
        moved.invalidate_recordset()
        self.assertEqual(moved.current_version_id, newer)
        routes = {
            'default': lambda: Version.with_context(default_department_id=mine.id).create(
                {'employee_id': outsider.id, 'date_version': date(2026, 1, 1)}),
            'template': lambda: Version.create({'employee_id': outsider.id, 'date_version': date(2026, 1, 1),
                                                'contract_template_id': template.id, 'department_id': mine.id}),
            'later date': lambda: Version.create({'employee_id': outsider.id, 'date_version': date(2099, 1, 1),
                                                  'department_id': mine.id}),
            'version department': lambda: outsider.version_id.with_user(officer).write({'department_id': mine.id}),
            'archive the newer version': lambda: newer.with_user(officer).write({'active': False}),
            'delete the newer version': lambda: newer.with_user(officer).unlink(),
            'nested in a new employee': lambda: Employee.create(
                {'name': 'Nested S11', 'child_ids': [Command.update(outsider.id, {'department_id': mine.id})]}),
            'nested version in a new employee': lambda: Employee.create(
                {'name': 'Nested S11', 'version_ids': [Command.update(outsider.version_id.id,
                                                                      {'department_id': mine.id})]}),
            'former member, later date': lambda: Version.create(
                {'employee_id': moved.id, 'date_version': date(2099, 1, 1), 'department_id': mine.id}),
            'former member, old version moved ahead': lambda: older.with_user(officer).write(
                {'date_version': date(2099, 1, 1)}),
        }
        for name, change in routes.items():
            with self.subTest(change=name), self.assertRaises(AccessError), self.env.cr.savepoint():
                change()
        self.assertNotIn(slip, self.env['hr.payslip'].with_user(officer).search([]))
        # ordinary HR work is untouched, and a Payroll Manager may do it
        department.with_user(officer).write({'name': 'Renamed S11', 'manager_id': outsider.id})
        self.env['hr.employee'].with_user(officer).create({'name': 'New hire S11', 'department_id': mine.id})
        department.with_user(self.payroll_manager).write({'manager_id': own.id})
        self.assertIn(slip, self.env['hr.payslip'].with_user(officer).search([]))

    # S10 (re-review HIGH) state and entry come from the actions only: no direct confirm / cancel / draft / create
    def test_s10_state_is_action_only(self):
        run, slips = self._run()
        for user in (self.payroll_user, self.payroll_manager):
            for vals in ({'state': 'done'}, {'state': 'cancel'}, {'state': 'verify'}, {'move_id': False},
                         {'number': 'FAKE/1'}):
                with self.subTest(user=user.login, vals=vals), self.assertRaises(AccessError), self.env.cr.savepoint():
                    slips[0].with_user(user).write(vals)
            with self.subTest(user=user.login, create='done'), self.assertRaises(AccessError), self.env.cr.savepoint():
                self.env['hr.payslip'].with_user(user).create({
                    'employee_id': self.employee.id, 'contract_id': self.employee.version_id.id,
                    'struct_id': self.structure.id, 'date_from': self.period[0], 'date_to': self.period[1],
                    'state': 'done'})
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        slip = slips[0]
        move = slip.move_id
        # the double-posting path: cancel by write, then back to draft - refused at the first step
        with self.assertRaises(AccessError):
            slip.with_user(self.payroll_user).write({'state': 'cancel'})
        with self.assertRaises(UserError):
            slip.with_user(self.payroll_manager).action_payslip_draft()       # done -> draft: only via Cancel
        with self.assertRaises(UserError):
            slip.with_user(self.payroll_manager).refund_sheet()               # refund would skip the approver
        self.assertEqual((slip.state, slip.move_id), ('done', move))
        # the legitimate correction: cancel (reversal), then a manager may set the cancelled slip back to draft
        slip.with_user(self.payroll_manager).action_payslip_cancel()
        with self.assertRaises(AccessError):
            slip.with_user(self.payroll_user).action_payslip_draft()
        with self.assertRaises(UserError):
            slip.with_user(self.payroll_manager).action_payslip_draft()       # its batch is still approved
        self.assertEqual(self.env['account.move'].search_count([('reversed_entry_id', '=', move.id)]), 1)

    # S11 (re-review MEDIUM) inputs and worked days follow the officer scope and the company
    def test_s11_inputs_worked_days_scope(self):
        outsider = self._employee('Outsider D', 15000.0)
        hidden = self._slip(outsider)
        self.env['hr.payslip.input'].create({'payslip_id': hidden.id, 'name': 'Bonus', 'code': 'BONUS',
                                             'amount': 7000.0, 'contract_id': hidden.contract_id.id})
        for model in ('hr.payslip.input', 'hr.payslip.worked_days', 'hr.payslip.line'):
            field = 'slip_id' if model == 'hr.payslip.line' else 'payslip_id'
            with self.subTest(model=model):
                self.assertFalse(self.env[model].with_user(self.payroll_user).search([(field, '=', hidden.id)]))
                self.assertTrue(self.env[model].with_user(self.payroll_manager).search([(field, '=', hidden.id)])
                                or model == 'hr.payslip.worked_days')

    # S12 (second re-review MEDIUM) a kept batch cannot be deleted; submit recomputes typed figures; Cancel works on a
    # default tenant (OCA's 'Allow Canceling Payslips' left off)
    def test_s12_batch_kept_submit_recomputes_cancel_default(self):
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', False)
        run, slips = self._run()
        net = slips[0].line_ids.filtered(lambda ln: ln.code == 'NET')
        rule_net = net.total
        net.with_user(self.payroll_manager).write({'amount': 1.0, 'total': 1.0})   # typed before submit
        run.with_user(self.payroll_manager).action_nc_submit()
        self.assertEqual(slips[0].line_ids.filtered(lambda ln: ln.code == 'NET').total, rule_net)
        with self.assertRaises(UserError):
            run.with_user(self.payroll_manager).unlink()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        move = slips[0].move_id
        slips[0].with_user(self.payroll_manager).action_payslip_cancel()
        self.assertEqual(slips[0].state, 'cancel')
        self.assertTrue(move.exists())
        with self.assertRaises(UserError):
            run.with_user(self.payroll_manager).unlink()
