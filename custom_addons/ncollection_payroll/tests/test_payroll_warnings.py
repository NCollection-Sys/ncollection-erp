# -*- coding: utf-8 -*-
"""Payroll phase 3 (synthetic data): the controls and the salary increase."""
from datetime import date, datetime

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .common import PayrollCase


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollWarnings(PayrollCase):

    def _control(self, key):
        return self.env['ncollection.payroll.warning'].search([('key', '=', key)])

    def _keys(self, slip):
        slip.invalidate_recordset()
        return {control.key or control.name for control, _hint in slip._nc_slip_checks().get(slip.id, [])}

    def test_k01_what_a_payslip_warns_about(self):
        slip = self._slip()
        self.assertEqual(self._keys(slip), {'no_bank'})
        self.assertIn(self._control('no_bank').name, slip.nc_warning_check)
        self.assertFalse(slip.nc_warning_danger)
        twin = self._slip()
        self.assertIn('duplicate', self._keys(slip) & self._keys(twin))
        self.assertTrue(slip.nc_warning_danger)
        twin.action_payslip_cancel()
        self.assertNotIn('duplicate', self._keys(slip))
        self.company.nc_payroll_first_month = date(2027, 1, 1)
        self.company.nc_payslip_send = 'confirmed'
        self.employee.work_contact_id.email = False
        self.employee.write({'work_email': False, 'private_email': False, 'active': False})
        self.assertLessEqual({'early', 'no_email', 'archived'}, self._keys(slip))
        slip.contract_id.contract_date_end = date(2026, 10, 31)
        self.assertIn('contract_period', self._keys(slip))

    def test_k02_changed_after_computing(self):
        slip = self._slip()
        self.assertNotIn('outdated', self._keys(slip))
        slip.nc_computed_on = datetime(2020, 1, 1)
        self.assertIn('outdated', self._keys(slip))
        slip.compute_sheet()
        self.assertNotIn('outdated', self._keys(slip))

    def test_k03_leave_waiting_and_period(self):
        run = self.env['hr.payslip.run'].create({'name': 'W', 'date_start': date(2026, 11, 1),
                                                 'date_end': date(2026, 11, 29)})
        slip = self._slip(run=run)
        kind = self.env['hr.leave.type'].create({'name': 'L', 'requires_allocation': False, 'request_unit': 'day',
                                                 'leave_validation_type': 'hr'})
        leave = self.env['hr.leave'].create({
            'employee_id': self.employee.id, 'holiday_status_id': kind.id,
            'request_date_from': date(2026, 11, 9), 'request_date_to': date(2026, 11, 9)})
        self.assertEqual(leave.state, 'confirm')
        self.assertLessEqual({'leave_waiting', 'period'}, self._keys(slip))
        self.assertEqual((run.nc_warning_count, run.nc_blocked_count), (1, 0))
        self.assertEqual(self.env['hr.payslip'].search(run.action_nc_warnings()['domain']), slip)

    def test_k04_a_manager_changes_the_controls(self):
        slip = self._slip()
        control = self._control('no_bank')
        with self.assertRaises(AccessError):
            control.with_user(self.payroll_user).write({'active': False})
        managed = control.with_user(self.payroll_manager)
        with self.assertRaises(UserError):
            managed.write({'domain': "[('id', '=', 1)]"})
        with self.assertRaises(UserError):
            managed.unlink()
        with self.assertRaises(AccessError):
            managed.create({'name': 'X', 'key': 'x', 'target': 'hr.employee'})
        managed.level = 'danger'
        slip.invalidate_recordset()
        self.assertIn(control.name, slip.nc_warning_danger)
        managed.active = False
        self.assertFalse(self._keys(slip))
        data = self.env['hr.payslip'].with_user(self.payroll_manager).nc_payroll_dashboard()
        self.assertNotIn('no_bank', [w['key'] for w in data['warnings']])

    def test_k05_own_controls_keep_the_scope(self):
        hidden = self._employee('Out of scope K', 7000.0)
        Warning_ = self.env['ncollection.payroll.warning'].with_user(self.payroll_manager)
        own = Warning_.create({'name': 'High net', 'target': 'hr.payslip', 'level': 'danger',
                               'domain': "[('nc_net_amount', '>', 6500)]"})
        mine, small, other = self._slip(), self._slip(self.employee_b), self._slip(hidden)
        self.assertIn('High net', self._keys(mine))
        self.assertNotIn('High net', self._keys(small))
        Slip = self.env['hr.payslip']
        found = {w['key']: w for w in Slip.with_user(self.payroll_manager).nc_payroll_dashboard()['warnings']}
        self.assertEqual(found['own_%s' % own.id]['count'], len(mine | other))
        officer = {w['key']: w for w in Slip.with_user(self.payroll_user).nc_payroll_dashboard()['warnings']}
        self.assertEqual(officer['own_%s' % own.id]['action']['domain'], [('id', 'in', mine.ids)])
        with self.assertRaises(ValidationError):
            Warning_.create({'name': 'Bad', 'target': 'hr.payslip', 'domain': "[('no_such_field', '=', 1)]"})
        with self.assertRaises(ValidationError):
            Warning_.create({'name': 'Code', 'target': 'hr.payslip', 'domain': "__import__('os')"})
        self.env.cr.execute("UPDATE ncollection_payroll_warning SET domain = %s WHERE id = %s",
                            ["[('gone', '=', 1)]", own.id])
        own.invalidate_recordset()
        data = Slip.with_user(self.payroll_manager).nc_payroll_dashboard()
        self.assertIn('own_%s' % own.id, [w['key'] for w in data['warnings']], 'a broken filter is told, not a crash')
        self.assertTrue(mine.with_user(self.payroll_user).nc_warning_count >= 1)

    # ------------------------------------------------------------------ salary increase
    def test_k06_raise_for_several(self):
        Raise = self.env['ncollection.payroll.raise']
        with self.assertRaises(AccessError):
            Raise.with_user(self.payroll_user).create({})
        slip = self._slip()
        old = self.employee.version_id
        form = Form(Raise.with_user(self.payroll_manager).with_context(
            active_model='hr.employee', active_ids=(self.employee | self.employee_b).ids))
        form.date = date(2026, 11, 1)
        form.percent = 10
        form.with_allowances = True
        with form.line_ids.edit(1) as line:
            self.assertEqual((line.wage, line.new_wage), (6000.0, 6600.0))
            line.new_wage = 7000.0
        form.save().action_apply()
        new = self.employee._get_version(date(2026, 11, 1))
        self.assertNotEqual(new, old)
        self.assertEqual((old.wage, new.wage, new.nc_housing_allowance, new.nc_transport_allowance),
                         (9000.0, 9900.0, 3300.0, 660.0))
        self.assertEqual(new.contract_date_start, old.contract_date_start, 'the same contract goes on')
        self.assertEqual(self.employee_b._get_version(date(2026, 11, 5)).wage, 7000.0)
        self.assertEqual(self.employee._get_version(date(2026, 10, 31)).wage, 9000.0)
        self.assertEqual(slip.contract_id, new)
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'NET'), 13860.0)

    def test_k07_raise_refusals(self):
        Raise = self.env['ncollection.payroll.raise'].with_user(self.payroll_manager)

        def wizard(employee, new_wage, day=date(2026, 11, 1)):
            return Raise.create({'date': day, 'employee_ids': [(6, 0, employee.ids)], 'line_ids': [
                (0, 0, {'employee_id': employee.id, 'new_wage': new_wage})]})
        for args in ((self.employee, 0.0), (self.employee, 9999.0, date(2024, 1, 1))):
            with self.assertRaises(UserError):
                wizard(*args).action_apply()
        other = self.env['res.company'].create({'name': 'Other company R'})
        stranger = self.env['hr.employee'].create({'name': 'Elsewhere', 'company_id': other.id})
        with self.assertRaises(UserError):
            wizard(stranger, 5000.0).action_apply()
