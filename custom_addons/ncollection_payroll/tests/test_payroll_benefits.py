# -*- coding: utf-8 -*-
"""End of service, leave paid out, provisions and social insurance, on an invented country (XX is not used by any
localization): what a new country needs is data, and this proves it. Figures are computed by hand from the module's
own formulas."""
import importlib.util
from datetime import date

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tools.misc import file_path

from .common import PayrollCase


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollBenefits(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.country = cls.env['res.country'].search([('code', '=', 'KM')], limit=1)
        cls.company.country_id = cls.country
        cls.acc_provision = cls.env['account.account'].create({
            'name': 'Provision (test)', 'code': 'TPROV', 'account_type': 'liability_current'})
        for code in ('rule_eos', 'rule_leave_pay'):
            ref('ncollection_payroll.' + code).account_debit = cls.acc_expense
        for code in ('rule_eos_provision', 'rule_leave_provision', 'rule_insurance_employer'):
            ref('ncollection_payroll.' + code).write({
                'account_debit': cls.acc_expense.id, 'account_credit': cls.acc_provision.id})
        ref('ncollection_payroll.rule_insurance_employee').account_debit = cls.acc_provision
        cls.structure_country = ref('ncollection_payroll.structure_country')
        cls.structure_country.company_id = cls.company
        cls.version = cls.employee_b.version_id          # wage 6 000, no allowance, contract from 1 January 2025

    @classmethod
    def _param(cls, code, value, start=date(2020, 1, 1)):
        return cls.env['ncollection.payroll.parameter'].create({
            'country_code': 'KM', 'code': code, 'name': code, 'value': value, 'date_from': start, 'source': 'test'})

    def _tiers(self, **extra):
        values = {'TIERS': 2, 'T1_YEARS': 1, 'T1_DAYS': 15, 'T2_DAYS': 30, **extra}
        for code, value in values.items():
            self._param('KM_EOS_' + code, value)

    def _leave_type(self, days=0.0, **vals):
        leave_type = self.env['hr.leave.type'].create({
            'name': 'Annual (test)', 'company_id': self.company.id, 'requires_allocation': not vals.get('unpaid'),
            'leave_validation_type': 'no_validation', 'request_unit': 'day', **vals})
        if days:
            allocation = self.env['hr.leave.allocation'].create({
                'name': 'A', 'holiday_status_id': leave_type.id, 'employee_id': self.employee_b.id,
                'number_of_days': days, 'date_from': date(2025, 1, 1)})
            if allocation.state != 'validate':
                allocation.action_approve()
        return leave_type

    # ------------------------------------------------------------------ end of service
    def test_b01_nothing_changes_until_asked(self):
        self.version.contract_date_end = date(2026, 11, 30)
        slip = self._slip(self.employee_b)
        for code in ('EOS', 'LEAVE_PAY', 'EOS_PROVISION', 'LEAVE_PROVISION', 'INS_EE', 'INS_ER'):
            self.assertEqual(self._line(slip, code), 0.0, code)
        self.assertEqual(self._line(slip, 'NET'), 6000.0)

    def test_b02_company_benefit_only_on_the_last_payslip(self):
        self.version.write({'nc_eos_scheme': 'company', 'nc_eos_days': 30})
        self.assertEqual(self._line(self._slip(self.employee_b), 'EOS'), 0.0)
        self.version.contract_date_end = date(2026, 11, 30)          # 699 days from 1 January 2025
        slip = self._slip(self.employee_b)
        expected = round(699 / 365 * 6000, 2)
        self.assertAlmostEqual(self._line(slip, 'EOS'), expected, 2)
        self.assertAlmostEqual(self._line(slip, 'NET'), 6000 + expected, 2)
        self.version.nc_eos_scheme = 'none'
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'EOS'), 0.0)

    def test_b03_country_tiers_minimum_cap_and_resignation(self):
        self._tiers(MIN_YEARS=1)
        self.version.contract_date_end = date(2026, 11, 30)
        years = 699 / 365
        full = (15 + (years - 1) * 30) * 200
        slip = self._slip(self.employee_b)
        self.assertAlmostEqual(self._line(slip, 'EOS'), full, 2)
        self.assertTrue(slip.nc_unverified_parameters)               # new country, nobody checked the figures yet
        for code, value in (('RESIGN_TIERS', 2), ('R1_YEARS', 1), ('R1_SHARE', 0.5), ('R2_YEARS', 5), ('R2_SHARE', 1)):
            self._param('KM_EOS_' + code, value)
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'EOS'), full, 2, 'no reason of departure: the full benefit')
        self.employee_b.departure_reason_id = self.env.ref('hr.departure_resigned')
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'EOS'), full / 2, 2)
        self.employee_b.departure_reason_id = False
        self._param('KM_EOS_CAP_MONTHS', 0.5)
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'EOS'), 3000.0, 2)
        self.version.contract_date_start = date(2026, 6, 1)          # less than one year
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'EOS'), 0.0)

    def test_b04_unpaid_leave_is_not_service(self):
        unpaid = self._leave_type(unpaid=True)
        years = self.env['hr.payslip']._nc_service_years(self.version, date(2026, 11, 30))
        self.assertAlmostEqual(years, 699 / 365, 6)
        # ten calendar days: the weekend inside the leave counts too
        leave = self.env['hr.leave'].create({
            'name': 'U', 'holiday_status_id': unpaid.id, 'employee_id': self.employee_b.id,
            'request_date_from': date(2026, 3, 2), 'request_date_to': date(2026, 3, 11)})
        if leave.state != 'validate':
            leave.action_approve()
        years = self.env['hr.payslip']._nc_service_years(self.version, date(2026, 11, 30))
        self.assertAlmostEqual(years, 689 / 365, 6)
        self.assertAlmostEqual(self.env['hr.payslip']._nc_service_years(self.version, date(2026, 3, 5)),
                               (429 - 4) / 365, 6)

    # ------------------------------------------------------------------ provisions
    def test_b05_provisions_add_up_to_the_benefit(self):
        self._tiers(MIN_YEARS=1)
        self.company.write({'nc_provision_eos': True, 'nc_provision_leave': True, 'nc_annual_leave_days': 30})
        self.version.write({'contract_date_start': date(2026, 1, 1), 'contract_date_end': date(2027, 2, 14)})
        total, day = 0.0, 1
        for index in range(14):
            start = date(2026 + index // 12, index % 12 + 1, day)
            end = date(2026 + (index + 1) // 12, (index + 1) % 12 + 1, 1)
            slip = self._slip(self.employee_b, (start, date.fromordinal(end.toordinal() - 1)))
            self.assertAlmostEqual(self._line(slip, 'NET') - self._line(slip, 'EOS'),
                                   6000.0 if index < 13 else 3000.0, 2, 'never in net; the last month is half')
            total += self._line(slip, 'EOS_PROVISION')
            if index == 0:
                self.assertAlmostEqual(self._line(slip, 'EOS_PROVISION'), 31 / 365 * 15 * 200, 2)
                self.assertAlmostEqual(self._line(slip, 'LEAVE_PROVISION'), 30 / 12 * 200, 2)
        self.assertGreater(self._line(slip, 'EOS'), 0.0)
        self.assertAlmostEqual(total, self._line(slip, 'EOS'), 1)
        self.assertAlmostEqual(self._line(slip, 'LEAVE_PROVISION'), 30 / 12 * 200 * 14 / 28, 2)

    def test_b06_last_month_reverses_what_is_not_due(self):
        self._tiers(MIN_YEARS=1)
        self.company.nc_provision_eos = True
        self.version.write({'contract_date_start': date(2026, 10, 1), 'contract_date_end': date(2026, 11, 30)})
        october = self._line(self._slip(self.employee_b, (date(2026, 10, 1), date(2026, 10, 31))), 'EOS_PROVISION')
        self.assertGreater(october, 0.0)
        last = self._slip(self.employee_b)
        self.assertEqual(self._line(last, 'EOS'), 0.0)
        self.assertAlmostEqual(self._line(last, 'EOS_PROVISION'), -october, 2)

    def test_b07_a_raise_is_caught_up(self):
        self.version.write({'nc_eos_scheme': 'company', 'nc_eos_days': 30})
        self.company.nc_provision_eos = True
        raised = self.employee_b.create_version({'date_version': date(2026, 11, 1), 'wage': 9000.0})
        slip = self.env['hr.payslip'].create({
            'employee_id': self.employee_b.id, 'contract_id': raised.id, 'struct_id': self.structure.id,
            'date_from': self.period[0], 'date_to': self.period[1]})
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'EOS_PROVISION'), 699 / 365 * 9000 - 669 / 365 * 6000, 1)

    def test_b08_entries_are_balanced(self):
        self.version.write({'nc_eos_scheme': 'company', 'nc_eos_days': 30})
        self.company.write({'nc_provision_eos': True, 'nc_provision_leave': True, 'nc_annual_leave_days': 30})
        run = self.env['hr.payslip.run'].create({'name': 'B', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slip = self._slip(self.employee_b, run=run)
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        lines = slip.move_id.line_ids
        booked = self._line(slip, 'EOS_PROVISION') + self._line(slip, 'LEAVE_PROVISION')
        self.assertGreater(booked, 0.0)
        self.assertAlmostEqual(-sum(lines.filtered(lambda ln: ln.account_id == self.acc_provision).mapped('balance')),
                               booked, 2)
        self.assertFalse(lines.filtered(lambda ln: ln.account_id not in (
            self.acc_provision | self.acc_expense | self.acc_payable)), 'no adjustment line')

    # ------------------------------------------------------------------ leave
    def test_b09_leave_left_is_paid_when_leaving(self):
        self.company.write({'nc_annual_leave_type_id': self._leave_type(12.0).id, 'nc_payslip_leave_balance': True})
        self.version.nc_housing_allowance = 1500.0
        self.assertEqual(self._line(self._slip(self.employee_b), 'LEAVE_PAY'), 0.0)
        self.version.contract_date_end = date(2026, 11, 20)
        slip = self._slip(self.employee_b)
        self.assertAlmostEqual(self._line(slip, 'LEAVE_PAY'), 12 * 200, 2)
        self.company.write({'nc_leave_pay_basis': 'full', 'nc_leave_month_days': 25})
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'LEAVE_PAY'), 12 * 300, 2)
        self.assertEqual(slip._nc_leave_balance_to_print()['days'], 12.0)
        html = self.env['ir.actions.report']._render_qweb_html('payroll.action_report_payslip', slip.ids)[0]
        self.assertIn(b'nc-payslip-leave', html)

    # ------------------------------------------------------------------ insurance
    def test_b10_a_country_is_a_scheme_and_parameters(self):
        Scheme = self.env['ncollection.payroll.insurance.scheme']
        self.version.struct_id = self.structure_country

        def compute():
            slip = self.env['hr.payslip'].create({
                'employee_id': self.employee_b.id, 'contract_id': self.version.id,
                'struct_id': self.structure_country.id, 'date_from': self.period[0], 'date_to': self.period[1]})
            slip.compute_sheet()
            return self._line(slip, 'INS_EE'), self._line(slip, 'INS_ER'), self._line(slip, 'NET')
        self.assertEqual(compute(), (0.0, 0.0, 6000.0))
        scheme = Scheme.create({'name': 'KM', 'country_code': 'KM', 'code': 'KM_SI', 'applies_to': 'nationals',
                                'wage_basis': 'basic_housing'})
        self._param('KM_SI_EE', 0.1)
        self._param('KM_SI_ER', 0.2)
        self.assertEqual(compute(), (0.0, 0.0, 6000.0), 'nationality unknown')
        self.employee_b.country_id = self.env.ref('base.fr')
        self.assertEqual(compute()[0], 0.0)
        self.employee_b.country_id = self.country
        self.assertEqual(compute(), (-600.0, 1200.0, 5400.0))
        self.version.nc_housing_allowance = 1000.0
        self.assertEqual(compute()[:2], (-700.0, 1400.0))
        self._param('KM_SI_MAX', 5000)
        self.assertEqual(compute()[:2], (-500.0, 1000.0))
        self._param('KM_SI_MIN', 3000)
        self.version.nc_insurance_wage = 2000.0
        self.assertEqual(compute()[:2], (-300.0, 600.0))
        self._param('KM_SI_SUPPORT', 0.05)
        self._param('KM_SI_SUPPORT_BELOW', 4000)
        self.assertEqual(compute()[:2], (-300.0, 450.0))
        self.version.nc_insurance_wage = 4000.0
        self.assertEqual(compute()[:2], (-400.0, 800.0))
        self.version.nc_insurance_exempt = True
        self.assertEqual(compute()[0], 0.0)
        self.version.write({'nc_insurance_exempt': False, 'nc_insurance_scheme_id': scheme.id})
        self.employee_b.country_id = self.env.ref('base.fr')
        self.assertEqual(compute()[0], -400.0, 'a scheme chosen on the contract wins')

    # ------------------------------------------------------------------ report, settings, access
    def test_b11_balance_report(self):
        self.version.write({'nc_eos_scheme': 'company', 'nc_eos_days': 30})
        self.company.nc_annual_leave_type_id = self._leave_type(10.0)
        Wizard = self.env['ncollection.payroll.balance.wizard']
        with self.assertRaises(AccessError):
            Wizard.with_user(self.payroll_user).create({'date': date(2026, 11, 30)})
        wizard = Wizard.with_user(self.payroll_manager).create({'date': date(2026, 11, 30),
                                                                'employee_ids': self.employee_b.ids})
        line = self.env['ncollection.payroll.balance'].with_user(self.payroll_manager).browse(
            wizard.action_show()['res_id'])
        self.assertAlmostEqual(line.eos_due, 699 / 365 * 6000, 1)
        self.assertEqual((line.leave_days, line.leave_due, line.eos_booked), (10.0, 2000.0, 0.0))
        self.assertAlmostEqual(line.total_due, line.eos_due + 2000.0, 2)
        with self.assertRaises(AccessError):
            line.with_user(self.payroll_manager2).read(['eos_due'])
        everyone = Wizard.with_user(self.payroll_manager).create({'date': date(2026, 11, 30)}).action_show()
        found = self.env['ncollection.payroll.balance'].with_user(self.payroll_manager).search(everyone['domain'])
        self.assertLessEqual(self.employee | self.employee_b, found.employee_id)

    def test_b12_settings_write_the_accounts(self):
        Settings = self.env['ncollection.payroll.settings'].with_user(self.payroll_manager)
        rule = self.env.ref
        with self.assertRaises(ValidationError):
            Settings.create({'nc_provision_eos': True, 'eos_expense_id': False,
                             'eos_liability_id': False}).action_save()
        with self.assertRaises(ValidationError):
            Settings.create({'nc_provision_eos': True, 'eos_expense_id': self.acc_expense.id,
                             'eos_liability_id': self.acc_expense.id}).action_save()
        with self.assertRaises(ValidationError):
            Settings.create({'nc_payroll_closing_day': 40}).action_save()
        Settings.create({'nc_provision_eos': True, 'eos_expense_id': self.acc_loan.id,
                         'eos_liability_id': self.acc_provision.id, 'insurance_expense_id': self.acc_expense.id,
                         'insurance_liability_id': self.acc_payable.id}).action_save()
        self.assertTrue(self.company.nc_provision_eos)
        self.assertEqual(rule('ncollection_payroll.rule_eos').account_debit, self.acc_provision)
        self.assertEqual(rule('ncollection_payroll.rule_eos_provision').account_debit, self.acc_loan)
        self.assertEqual(rule('ncollection_payroll.rule_insurance_employee').account_debit, self.acc_payable)
        self.assertEqual(rule('ncollection_payroll.rule_insurance_employer').account_credit, self.acc_payable)
        Settings.create({'nc_provision_eos': False}).action_save()
        self.assertEqual(rule('ncollection_payroll.rule_eos').account_debit, self.acc_loan, 'back to the expense')

    def test_b13_an_officer_cannot_see_or_change_the_benefits(self):
        with self.assertRaises(AccessError):
            self.version.with_user(self.payroll_user).read(['nc_insurance_wage'])
        with self.assertRaises(AccessError):
            self.version.with_user(self.payroll_user).write({'nc_eos_days': 90})
        with self.assertRaises(AccessError):
            self.env['ncollection.payroll.insurance.scheme'].with_user(self.payroll_user).create(
                {'name': 'X', 'country_code': 'KM', 'code': 'X'})
        with self.assertRaises(ValidationError):
            self.version.nc_insurance_wage = -1

    def test_b14_dashboard_period(self):
        self.company.nc_payroll_closing_day = 31
        data = self.env['hr.payslip'].with_user(self.payroll_manager).nc_payroll_dashboard()
        self.assertGreaterEqual(data['period']['days_left'], 0)
        self.assertNotIn('schedule', [w['key'] for w in data['warnings']])
        officer = self.env['hr.payslip'].with_user(self.payroll_user).nc_payroll_dashboard()
        self.assertFalse(officer['period']['run'] or officer['period']['can_create'])

    def test_b15_upgrade(self):
        names = ('rule_eos', 'rule_leave_pay', 'rule_eos_provision', 'rule_leave_provision')
        rules = self.env['hr.salary.rule'].union(*(self.env.ref('ncollection_payroll.' + n) for n in names))
        self.structure.rule_ids -= rules
        rules.write({'account_debit': False, 'account_credit': False})
        spec = importlib.util.spec_from_file_location('nc_payroll_post2', file_path(
            'ncollection_payroll/migrations/19.0.1.10.0/post-migration.py'))
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        for _run in range(2):
            script.migrate(self.env.cr, '19.0.1.9.0')
            self.env.invalidate_all()
            self.assertEqual(rules & self.structure.rule_ids, rules)
            self.assertEqual(self.env.ref('ncollection_payroll.rule_eos').account_debit, self.acc_expense)
            self.assertFalse(self.env.ref('ncollection_payroll.rule_eos_provision').account_debit)

    def test_b16_amounts_of_the_payslip(self):
        self.version.write({'nc_eos_scheme': 'company', 'nc_eos_days': 30})
        self.company.nc_provision_eos = True
        slip = self._slip(self.employee_b)
        self.assertEqual((slip.nc_gross_amount, slip.nc_net_amount), (6000.0, 6000.0))
        self.assertAlmostEqual(slip.nc_company_cost, 6000 + self._line(slip, 'EOS_PROVISION'), 2)
        self.version.contract_date_end = date(2026, 11, 30)          # paid out of the provision: no second cost
        slip.compute_sheet()
        self.assertAlmostEqual(slip.nc_company_cost, 6000 + self._line(slip, 'EOS_PROVISION'), 2)
        self.assertGreater(slip.nc_net_amount, 12000.0)
        for model, view in (('hr.payslip', 'form'), ('hr.payslip', 'list'), ('hr.employee', 'form')):
            self.env[model].with_user(self.payroll_manager).get_view(view_type=view)
