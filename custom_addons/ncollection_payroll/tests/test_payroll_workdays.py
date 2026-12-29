# -*- coding: utf-8 -*-
"""Payroll phase 3 (synthetic data): the work-day register, parts of a month, late leave, reports."""
from datetime import date

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import PayrollCase

OCT = (date(2026, 10, 1), date(2026, 10, 31))
DEC = (date(2026, 12, 1), date(2026, 12, 31))


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollWorkdays(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        for code in ('rule_prorata', 'rule_extra', 'rule_premium', 'rule_late_leave'):
            ref('ncollection_payroll.' + code).account_debit = cls.acc_expense
        cls.attendance = ref('hr_work_entry.work_entry_type_attendance')
        cls.unpaid_type = ref('hr_work_entry.work_entry_type_unpaid_leave')
        cls.version = cls.employee_b.version_id

    def _leave(self, first, last, employee=None, **vals):
        kind = self.env['hr.leave.type'].create({
            'name': 'Leave (test)', 'unpaid': True, 'requires_allocation': False, 'request_unit': 'day', **vals})
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': (employee or self.employee_b).id, 'holiday_status_id': kind.id,
            'request_date_from': first, 'request_date_to': last})
        leave.sudo().action_approve() if leave.state != 'validate' else None
        self.assertEqual(leave.state, 'validate')
        return leave

    @staticmethod
    def _days(slip):
        return {line.code: (line.number_of_days, line.number_of_hours, line.nc_amount)
                for line in slip.worked_days_line_ids}

    # ------------------------------------------------------------------ the register on the payslip
    def test_w01_days_hours_and_their_pay(self):
        slip = self._slip(self.employee_b)
        self.assertEqual(self._days(slip), {'WORK100': (21.0, 168.0, 6000.0)})
        self._leave(date(2026, 11, 9), date(2026, 11, 10))
        slip.compute_sheet()
        days = self._days(slip)
        self.assertEqual(days['WORK100'][:2], (19.0, 152.0))
        self.assertEqual(days['LEAVE90'], (2.0, 16.0, 0.0))
        self.assertAlmostEqual(days['WORK100'][2], 6000.0 - 2 * 200, 2)
        self.assertEqual(self._line(slip, 'UNPAID'), -400.0, 'the leave is not counted again by the register')
        self.assertEqual((slip.nc_worked_days, slip.nc_worked_hours), (19.0, 152.0))

    def test_w02_manual_days_change_the_pay(self):
        slip = self._slip(self.employee_b)
        entries = slip._nc_work_entries()
        entries.filtered(lambda e: e.date == date(2026, 11, 3)).write({'work_entry_type_id': self.unpaid_type.id})
        Type = self.env['hr.work.entry.type']
        night = Type.create({'name': 'Night shift', 'code': 'TNIGHT', 'amount_rate': 1.5, 'nc_premium_day': 20.0})
        entries.filtered(lambda e: e.date == date(2026, 11, 4)).write({'work_entry_type_id': night.id})
        bonus = Type.create({'name': 'Inventory', 'code': 'TEXTRA', 'amount_rate': 2.0, 'is_extra_hours': True,
                             'nc_premium_hour': 5.0})
        self.env['hr.work.entry'].create({'employee_id': self.employee_b.id, 'date': date(2026, 11, 5),
                                          'duration': 3.0, 'work_entry_type_id': bonus.id})
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'UNPAID'), -200.0)
        self.assertAlmostEqual(self._line(slip, 'EXTRA'), (8 * 0.5 + 3 * 2.0) * 6000 / 30 / 8, 2)
        self.assertEqual(self._line(slip, 'PREMIUM'), 20.0 + 15.0)
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'UNPAID'), -200.0, 'the corrections of HR stay')

    def test_w03_the_register_is_closed_by_the_payslip(self):
        slip = self._slip(self.employee_b)
        slip.action_payslip_done()
        entry = slip._nc_work_entries()[:1]
        self.assertEqual(entry.state, 'validated')
        with self.assertRaises(UserError):
            entry.with_user(self.payroll_manager).write({'duration': 1.0})
        with self.assertRaises(UserError):
            entry.with_user(self.payroll_manager).write({'state': 'draft'})
        slip.action_payslip_cancel()
        self.assertEqual(entry.state, 'draft')
        entry.with_user(self.payroll_manager).write({'duration': 4.0})

    def test_w04_public_holiday_and_types_without_a_time_type(self):
        self.env['resource.calendar.leaves'].create({
            'name': 'National day', 'company_id': self.company.id, 'date_from': '2026-11-16 00:00:00',
            'date_to': '2026-11-16 23:59:59'})
        days = self._days(self._slip(self.employee_b))
        self.assertEqual(days['NCPUBHOL'][0], 1.0)
        self.assertAlmostEqual(sum(row[2] for row in days.values()), 6000.0, 2, 'a public holiday is paid')

    # ------------------------------------------------------------------ part of a month
    def test_w05_part_of_a_month(self):
        self.version.contract_date_start = date(2026, 11, 16)
        slip = self._slip(self.employee_b)
        self.assertEqual(self._line(slip, 'PRORATA'), -3000.0)
        self.assertEqual(self._line(slip, 'GROSS'), 3000.0)
        self.assertEqual(self._days(slip)['OUT'][0], 15.0)
        self.assertEqual(self._days(slip)['WORK100'], (11.0, 88.0, 3000.0))
        for method, pay in (('working', 6000.0 * 11 / 21), ('thirty', 3000.0), ('full', 6000.0)):
            self.company.nc_part_month = method
            slip.compute_sheet()
            self.assertAlmostEqual(self._line(slip, 'GROSS'), pay, 2, method)
        self.company.nc_part_month = 'thirty'
        self.version.contract_date_start = date(2026, 12, 17)               # 15 of the 31 days
        self.assertAlmostEqual(self._line(self._slip(self.employee_b, DEC), 'GROSS'), 3000.0, 2)

    def test_w06_a_raise_inside_the_month(self):
        self.employee_b.create_version({'date_version': date(2026, 11, 16), 'wage': 9000.0})
        slip = self._slip(self.employee_b)
        first = self.employee_b._get_version(date(2026, 11, 1))
        self.assertIn(slip.contract_id, self.employee_b.version_ids)
        self.assertAlmostEqual(self._line(slip, 'GROSS'), 7500.0, 2, 'half the month at each salary')
        slip.contract_id = first
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'GROSS'), 7500.0, 2, 'whichever version the payslip carries')

    # ------------------------------------------------------------------ late leave
    def test_w07_late_leave_both_ways_and_once(self):
        self.company.nc_late_leave = True
        october = self._slip(self.employee_b, OCT)
        october.action_payslip_done()
        leave = self._leave(date(2026, 10, 12), date(2026, 10, 13))
        november = self._slip(self.employee_b)
        self.assertEqual(self._line(november, 'LATE_LEAVE'), -400.0)
        self.assertEqual(november.nc_late_leave_ids.source_payslip_id, october)
        november.compute_sheet()
        self.assertEqual(self._line(november, 'LATE_LEAVE'), -400.0, 'computing twice takes it once')
        november.action_payslip_done()
        self.assertEqual(self._line(self._slip(self.employee_b, DEC), 'LATE_LEAVE'), 0.0)
        leave.sudo().action_refuse()
        december = self._slip(self.employee_b, DEC)
        self.assertEqual(self._line(december, 'LATE_LEAVE'), 400.0, 'given back when the leave is refused')
        self.company.nc_late_leave = False
        december.compute_sheet()
        self.assertEqual(self._line(december, 'LATE_LEAVE'), 0.0)
        self.assertFalse(december.nc_late_leave_ids)

    def test_w08_late_leave_tells_the_chosen_person(self):
        self.company.nc_late_leave_user_id = self.payroll_manager
        slip = self._slip(self.employee_b, OCT)
        slip.action_payslip_done()
        self.assertFalse(slip.activity_ids)
        self._leave(date(2026, 10, 12), date(2026, 10, 12))
        self.assertEqual(slip.activity_ids.user_id, self.payroll_manager)

    # ------------------------------------------------------------------ reports and access
    def test_w09_reports_keep_the_scope(self):
        hidden = self._employee('Out of scope W', 7000.0)
        self._slip(hidden)
        self._slip(self.employee_b)
        for model, field in (('hr.payslip', 'employee_id'), ('hr.payslip.worked_days', 'nc_employee_id')):
            groups = self.env[model].with_user(self.payroll_user).formatted_read_group([], [field], ['__count'])
            self.assertNotIn(hidden.id, [g[field][0] for g in groups if g[field]], model)
            with self.assertRaises(AccessError):
                self.env[model].with_user(self.plain).formatted_read_group([], [field], ['__count'])
        slip = self._slip(self.employee_b)
        self.assertEqual((slip.nc_gross_amount, slip.nc_net_amount), (6000.0, 6000.0))
        with self.assertRaises(ValidationError):
            self.unpaid_type.nc_premium_hour = -1.0

    def test_w10_officer_prepares_with_the_register(self):
        slip = self.env['hr.payslip'].with_user(self.payroll_user).create({
            'employee_id': self.employee_b.id, 'contract_id': self.version.id, 'struct_id': self.structure.id,
            'date_from': self.period[0], 'date_to': self.period[1]})
        slip.compute_sheet()
        self.assertEqual((slip.nc_worked_days, slip.nc_net_amount), (21.0, 6000.0))
        stranger = self._employee('Out of scope X', 7000.0)
        slip.contract_id = stranger.version_id
        with self.assertRaises(UserError):
            slip.compute_sheet()
        slip.contract_id = self.version
        action = slip.action_nc_work_entries()
        self.assertEqual(len(self.env['hr.work.entry'].with_user(self.payroll_user).search(action['domain'])), 21)
