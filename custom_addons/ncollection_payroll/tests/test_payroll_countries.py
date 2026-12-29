# -*- coding: utf-8 -*-
"""Payroll phase 3 (synthetic data): insurance branches, income tax, the figures of the countries.

The expected amounts are worked out by hand from the figures shipped as data: they prove the calculation, not the
law."""
from datetime import date

from odoo.exceptions import AccessError, RedirectWarning, ValidationError
from odoo.tests import tagged

from .common import PayrollCase

COUNTRIES = ('SA', 'KW', 'QA', 'BH', 'OM', 'JO', 'IQ', 'LB', 'LY', 'MA', 'TN', 'DZ')


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollCountries(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.structure = cls.env.ref('ncollection_payroll.structure_country')
        for name in ('rule_insurance_employee', 'rule_insurance_employer', 'rule_income_tax'):
            cls.env.ref('ncollection_payroll.' + name).account_debit = cls.acc_expense
        cls.version = cls.employee_b.version_id

    def _in(self, code, wage, national=True, **version):
        country = self.env.ref('base.' + code.lower())
        self.company.country_id = country
        self.employee_b.country_id = country if national else self.env.ref('base.fr')
        self.version.write({'wage': wage, 'struct_id': self.structure.id, **version})
        return self._slip(self.employee_b)

    def _figures(self, slip):
        return tuple(round(self._line(slip, code), 2) for code in ('INS_EE', 'INS_ER', 'INCOME_TAX'))

    def test_n01_insurance_of_the_gulf(self):
        # housing counts, transport does not; the limit is 45,000
        self.assertEqual(self._figures(self._in('SA', 10000.0, nc_housing_allowance=2500.0,
                                                nc_transport_allowance=1000.0)), (-1218.75, 1468.75, 0.0))
        self.assertEqual(self._figures(self._in('SA', 50000.0, nc_housing_allowance=0.0,
                                                nc_transport_allowance=0.0)), (-4387.5, 5287.5, 0.0))
        self.assertEqual(self._figures(self._in('SA', 10000.0, national=False)), (0.0, 200.0, 0.0))
        self.version.nc_insurance_scheme_id = self.env.ref('ncollection_payroll.scheme_sa_gosin')
        self.assertEqual(self._figures(self._in('SA', 10000.0)), (-1075.0, 1275.0, 0.0), 'the rate of July 2026')
        self.version.nc_insurance_scheme_id = False
        # two branches: 8 % up to 2,750 and 2.5 % up to 1,500
        self.assertEqual(self._figures(self._in('KW', 3000.0)), (-257.5, 316.25, 0.0))
        self.assertEqual(self._figures(self._in('QA', 20000.0)), (-1400.0, 2800.0, 0.0))
        self.assertEqual(self._figures(self._in('QA', 20000.0, national=False)), (0.0, 0.0, 0.0))
        self.assertEqual(self._figures(self._in('BH', 1000.0)), (-80.0, 180.0, 0.0))
        self.assertEqual(self._figures(self._in('OM', 1000.0)), (-80.0, 145.0, 0.0))

    def test_n02_a_branch_that_depends_on_the_service(self):
        self.version.contract_date_start = date(2025, 1, 1)
        self.assertEqual(self._figures(self._in('BH', 1000.0, national=False)), (-10.0, 72.0, 0.0), '3 % and 4.2 %')
        self.version.contract_date_start = date(2022, 1, 1)
        self.assertEqual(self._figures(self._in('BH', 1000.0, national=False)), (-10.0, 114.0, 0.0), '3 % and 8.4 %')

    def test_n03_jordan_and_iraq(self):
        # 24,000 a year - 9,000: 5,000 at 5 %, 5,000 at 10 %, 5,000 at 15 % = 1,500
        self.assertEqual(self._figures(self._in('JO', 2000.0, marital='single')), (-150.0, 285.0, -125.0))
        self.assertEqual(self._figures(self._in('JO', 2000.0, marital='married'))[2], -29.17)     # 6,000 taxable: 350
        # 12,000,000 - 600,000 insurance - 4,500,000 - 400,000 = 6,500,000 taxable
        slip = self._in('IQ', 1000000.0, marital='married', children=2)
        self.assertEqual(self._figures(slip)[:2], (-50000.0, 120000.0))
        self.assertAlmostEqual(self._figures(slip)[2], -(7500 + 12500 + 50000 + 5500000 * 0.15) / 12, 1)

    def test_n04_maghreb(self):
        slip = self._in('MA', 10000.0, marital='married', children=1)
        insurance = 6000 * 0.0448 + 10000 * 0.0226
        taxable = 120000 - 12 * insurance - 30000
        tax = 20000 * 0.1 + 20000 * 0.2 + (taxable - 80000) * 0.3 - 1200
        self.assertEqual(self._figures(slip)[0], -round(insurance, 2))
        self.assertAlmostEqual(self._figures(slip)[2], -tax / 12, 2)
        self.assertAlmostEqual(self._figures(slip)[1], 6000 * 0.0898 + 800 + 411, 2)
        slip = self._in('TN', 2000.0, marital='married', children=6)
        net = 24000 - 12 * 193.6
        taxable = net - 2000 - 300 - 400
        self.assertAlmostEqual(self._figures(slip)[2], -(750 + (taxable - 10000) * 0.25 + taxable * 0.005) / 12, 2)
        # the published formula is continuous: nothing at 30,000 a month, 2,070 at 35,000
        self.version.nc_insurance_exempt = True
        self.assertEqual(self._figures(self._in('DZ', 30000.0))[2], 0.0)
        self.assertAlmostEqual(self._figures(self._in('DZ', 30100.0))[2],
                               -((361200 - 240000) * 0.23 / 12 - 1000) * 137 / 51 + 27925 / 8, 1)
        self.assertAlmostEqual(self._figures(self._in('DZ', 35000.0))[2], -2070.0, 0)
        self.assertAlmostEqual(self._figures(self._in('DZ', 60000.0))[2], -(55200 + 64800 - 18000) / 12, 2)
        slip = self._in('LY', 2000.0, marital='single', children=0, nc_insurance_exempt=False)
        taxable = 24000 - 12 * 122.5 - 1800
        self.assertAlmostEqual(self._figures(slip)[2], -(600 + (taxable - 12000) * 0.1) / 12, 2)

    def test_n05_bonus_unpaid_days_and_exemptions(self):
        self._in('JO', 2000.0, marital='single')
        self.env['ncollection.payroll.adjustment'].create({
            'name': 'Yearly bonus', 'employee_id': self.employee_b.id, 'kind': 'bonus', 'amount': 3000.0,
            'duration': 'once', 'date_start': date(2026, 11, 1)})
        slip = self._slip(self.employee_b)
        self.assertEqual(self._line(slip, 'BONUS'), 3000.0)
        self.assertEqual(self._figures(slip)[2], -(125.0 + 600.0), 'once on top of the year: 3,000 at 20 %')
        self.version.nc_tax_allowance = 1200.0
        slip.compute_sheet()
        self.assertEqual(self._figures(slip)[2], -(110.0 + 1200 * 0.15 + 1800 * 0.2), 'the allowance of the employee')
        self.version.nc_tax_exempt = True
        slip.compute_sheet()
        self.assertEqual(self._figures(slip)[2], 0.0)
        with self.assertRaises(ValidationError):
            self.version.nc_tax_allowance = -1
        with self.assertRaises(AccessError):
            self.version.with_user(self.payroll_user).read(['nc_tax_allowance'])

    def test_n06_end_of_service_by_country(self):
        self.version.write({'contract_date_start': date(2016, 12, 3), 'contract_date_end': date(2026, 11, 30)})
        resigned = self.env.ref('hr.departure_resigned')
        slip = self._in('SA', 6000.0, nc_housing_allowance=1500.0)
        full = 7500 * (5 * 0.5 + (3650 / 365 - 5))
        self.assertAlmostEqual(self._line(slip, 'EOS'), full, 0)
        self.employee_b.departure_reason_id = resigned
        self.version.contract_date_start = date(2020, 12, 1)
        slip = self._in('SA', 6000.0)
        years = (date(2026, 11, 30) - date(2020, 12, 1)).days + 1
        self.assertAlmostEqual(self._line(slip, 'EOS'), 7500 * (2.5 + years / 365 - 5) * 2 / 3, 0)
        slip = self._in('OM', 1000.0, national=False)
        self.assertAlmostEqual(self._line(slip, 'EOS'), 1000 * years / 365, 0)
        self.assertEqual(self._line(self._in('OM', 1000.0), 'EOS'), 0.0, 'a citizen has a pension')

    def test_n07_shipped_figures_are_unverified_and_sourced(self):
        Param = self.env['ncollection.payroll.parameter']
        shipped = Param.search([('country_code', 'in', COUNTRIES)])
        self.assertEqual(set(shipped.mapped('country_code')), set(COUNTRIES))
        self.assertFalse(shipped.filtered('verified'))
        self.assertFalse(shipped.filtered(lambda p: len(p.source or '') < 40))
        slip = self._in('SA', 6000.0)
        self.assertTrue(slip.nc_unverified_parameters)
        run = self.env['hr.payslip.run'].create({'name': 'SA', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slip.payslip_run_id = run
        run.with_user(self.payroll_manager).action_nc_submit()
        with self.assertRaises(RedirectWarning):
            run.with_user(self.payroll_manager2).action_nc_approve()
        action = Param.with_user(self.payroll_user)._nc_open('ncollection_payroll.action_payroll_parameter')
        self.assertEqual(action['context']['search_default_country_code'], 'SA')

    def test_n08_every_country_can_be_paid(self):
        """No missing figure: overtime, sick days, end of service and tax compute in each country that ships them."""
        Param = self.env['ncollection.payroll.parameter']
        for code in COUNTRIES:
            with self.subTest(country=code):
                slip = self._in(code, 1000000.0 if code == 'IQ' else 5000.0)
                self.assertGreater(slip.nc_net_amount, 0.0)
                param = slip._nc_plain_param([])
                codes = set(Param.search([('country_code', '=', code)]).mapped('code'))
                if code + '_OT_DAY' in codes:
                    self.assertLessEqual({code + '_OT_' + name for name in (
                        'DAY', 'NIGHT', 'REST', 'NIGHT_FROM', 'NIGHT_TO')}, codes)
                self.assertGreaterEqual(slip._nc_sick_unpaid_days(param), 0.0)
