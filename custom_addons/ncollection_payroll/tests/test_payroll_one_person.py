# -*- coding: utf-8 -*-
"""The default (owner decision 2026-12-29): the Owner runs the payroll alone, from the payslip to the posted entry.
The strict choice, a second person who approves, is what every other test of this module runs with."""
from datetime import date

from odoo.exceptions import AccessError, RedirectWarning, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import PayrollCase


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollOnePerson(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.nc_payroll_second_approver = False
        cls.owner = new_test_user(cls.env, login='pay_owner_t', groups='base.group_user,'
                                  'ncollection_core.group_role_owner', company_id=cls.company.id,
                                  company_ids=[(6, 0, cls.company.ids)])

    def _run(self):
        return self.env['hr.payslip.run'].with_user(self.owner).create(
            {'name': 'One person (test)', 'date_start': self.period[0], 'date_end': self.period[1]})

    def test_o1_a_new_company_starts_without_a_second_person(self):
        other = self.env['res.company'].create({'name': 'Payroll New Co (test)'})
        self.assertFalse(other.nc_payroll_second_approver)

    def test_o2_the_owner_confirms_a_payslip_without_a_batch(self):
        slip = self._slip().with_user(self.owner)
        slip.action_payslip_done()
        self.assertEqual(slip.state, 'done')
        self.assertEqual(slip.sudo().move_id.state, 'posted')
        with self.assertRaises(UserError):
            slip.compute_sheet()                                        # confirmed figures stay frozen
        with self.assertRaises(AccessError):
            self._slip(self.employee_b).with_user(self.payroll_user).action_payslip_done()     # still a manager's

    def test_o3_the_owner_approves_a_batch_in_one_step(self):
        run = self._run()
        slips = self._slip(run=run) | self._slip(self.employee_b, run=run)
        run.action_nc_approve()
        self.assertEqual((run.nc_approval_state, run.nc_submitted_by, run.nc_approved_by),
                         ('approved', self.owner, self.owner))
        run.action_nc_confirm_payslips()
        self.assertEqual(set(slips.mapped('state')), {'done'})

    def test_o4_a_payslip_of_an_open_batch(self):
        run = self._run()
        first, second = self._slip(run=run), self._slip(self.employee_b, run=run)
        first.with_user(self.owner).action_payslip_done()
        self.assertEqual((first.state, second.state), ('done', 'verify'))
        run.action_nc_submit()
        with self.assertRaises(UserError):
            second.with_user(self.owner).action_payslip_done()          # handed over for approval: wait for it
        run.action_nc_approve()
        run.action_nc_confirm_payslips()
        self.assertEqual(second.state, 'done')

    def test_o5_the_owner_approves_their_own_loan(self):
        loan = self.env['ncollection.payroll.loan'].with_user(self.owner).create({
            'employee_id': self.employee.id, 'amount': 900.0, 'installment_count': 3, 'date_start': date(2026, 11, 1)})
        loan.action_approve()
        self.assertEqual((loan.state, len(loan.line_ids)), ('approved', 3))

    def test_o6_an_unchecked_legal_figure_still_waits_and_shows_the_way(self):
        param = self.env['ncollection.payroll.parameter'].with_user(self.owner).create({
            'country_code': 'ZZ', 'code': 'ZZ_ONE', 'name': 'One', 'value': 0.1, 'date_from': date(2026, 1, 1),
            'source': 'Test source'})
        rule = self.env['hr.salary.rule'].create({
            'name': 'One', 'code': 'ZZO', 'sequence': 150, 'amount_select': 'code',
            'category_id': self.env.ref('ncollection_payroll.cat_ded').id, 'account_debit': self.acc_expense.id,
            'amount_python_compute': "result = -categories.BASIC * payroll.param('ZZ_ONE', 'ZZ')"})
        self.structure.rule_ids = [(4, rule.id)]
        slip = self._slip().with_user(self.owner)
        with self.assertRaises(RedirectWarning) as refused:
            slip.action_payslip_done()
        self.assertEqual(refused.exception.args[1]['domain'], [('id', 'in', param.ids)])
        param.action_verify()                                           # the person who entered it, alone
        slip.action_payslip_done()
        self.assertEqual(slip.state, 'done')

    def test_o9_a_contract_over_another_one_says_where_it_is(self):
        employee = self.env['hr.employee'].create({'name': 'Two records (test)', 'company_id': self.company.id})
        first = employee.version_id
        first.date_version = date(2026, 12, 13)
        second = employee.create_version({'date_version': date(2026, 12, 18)})
        second.write({'contract_date_start': date(2026, 12, 1), 'contract_date_end': date(2026, 12, 31)})
        with self.assertRaises(RedirectWarning) as refused:
            first.with_user(self.owner).write({'contract_date_start': date(2026, 12, 13)})
        self.assertIn('12/01/2026', refused.exception.args[0])
        self.assertEqual(refused.exception.args[1]['context'], {'version_id': second.id})
        first.with_user(self.owner).write({'contract_date_start': date(2027, 1, 1)})        # outside that period
        self.assertEqual(second.contract_date_end, date(2026, 12, 31))
        with self.assertRaises(ValidationError):
            second.write({'contract_date_end': date(2026, 11, 1)})                          # Odoo's own other check

    def test_o10_every_owner_works_on_everyones_payslips(self):
        slip = self.env['hr.payslip'].with_user(self.owner).create({
            'employee_id': self.employee_b.id, 'contract_id': self.employee_b.version_id.id,
            'struct_id': self.structure.id, 'date_from': self.period[0], 'date_to': self.period[1]})
        slip.compute_sheet()
        slip.action_payslip_done()
        self.assertEqual(slip.state, 'done')

    def test_o7_one_entry_per_batch_never_names_a_single_employee(self):
        self.company.nc_merged_entry = True
        with self.assertRaises(UserError):
            self._slip().with_user(self.owner).action_payslip_done()

    def test_o8_the_switch_is_in_the_payroll_settings(self):
        self.env['ncollection.payroll.settings'].with_user(self.owner).create(
            {'nc_payroll_second_approver': True}).action_save()
        self.assertTrue(self.company.nc_payroll_second_approver)
        with self.assertRaises(UserError):
            self._slip().with_user(self.owner).action_payslip_done()
