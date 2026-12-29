# -*- coding: utf-8 -*-
"""Gratuity worked examples (synthetic). Expected figures are computed by hand from the formula in the module
docstring, so they prove the implementation of THAT formula - not legal correctness."""
from datetime import date

from odoo.addons.ncollection_payroll.tests.common import PayrollCase
from odoo.tests import tagged


@tagged('post_install', '-at_install', 'nc_payroll')
class TestUAEGratuity(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.country_id = cls.env.ref('base.ae')
        cls.structure_ae = cls.env.ref('ncollection_payroll_uae.structure_uae')
        cls.structure_ae.company_id = cls.company

    def _final_slip(self, start, end, basic=10000.0):
        emp = self.env['hr.employee'].create({'name': 'UAE leaver (test)'})
        emp.version_id.write({'contract_date_start': start, 'contract_date_end': end, 'wage': basic,
                              'struct_id': self.structure_ae.id})
        slip = self.env['hr.payslip'].create({
            'employee_id': emp.id, 'contract_id': emp.version_id.id, 'struct_id': self.structure_ae.id,
            'date_from': end.replace(day=1), 'date_to': end})
        slip.compute_sheet()
        return slip

    def test_ae01_under_one_year_nothing(self):
        slip = self._final_slip(date(2026, 3, 1), date(2026, 11, 30))
        self.assertEqual(self._line(slip, 'AE_GRATUITY'), 0.0)

    def test_ae02_three_years(self):
        slip = self._final_slip(date(2023, 12, 1), date(2026, 11, 30))     # 1096 days
        years = 1096 / 365.0
        self.assertAlmostEqual(self._line(slip, 'AE_GRATUITY'), round(years * 21 * 10000 / 30, 2), places=2)

    def test_ae03_seven_years_two_rates(self):
        slip = self._final_slip(date(2019, 12, 1), date(2026, 11, 30))     # 2557 days
        years = 2557 / 365.0
        expected = (5 * 21 + (years - 5) * 30) * 10000 / 30
        self.assertAlmostEqual(self._line(slip, 'AE_GRATUITY'), round(expected, 2), places=2)

    def test_ae04_cap_two_years(self):
        slip = self._final_slip(date(1996, 1, 1), date(2026, 11, 30))     # 30+ years
        self.assertEqual(self._line(slip, 'AE_GRATUITY'), 240000.0)

    def test_ae05_not_on_ordinary_months_and_params_tracked(self):
        slip = self._final_slip(date(2020, 1, 1), date(2026, 11, 30))
        self.assertTrue(slip.nc_parameter_ids)
        self.assertTrue(all(p.country_code == 'AE' for p in slip.nc_parameter_ids))
        self.assertTrue(slip.nc_unverified_parameters, "shipped values are unverified until checked")
        emp = self.employee
        emp.version_id.struct_id = self.structure_ae
        ordinary = self._slip()
        self.assertEqual(self._line(ordinary, 'AE_GRATUITY'), 0.0)

    def _citizen(self, wage, scheme=None, **vals):
        emp = self.env['hr.employee'].create({'name': 'UAE citizen (test)', 'country_id': self.env.ref('base.ae').id})
        emp.version_id.write({'contract_date_start': date(2024, 1, 1), 'contract_date_end': date(2026, 11, 30),
                              'wage': wage, 'struct_id': self.structure_ae.id, **vals})
        if scheme:
            emp.version_id.nc_insurance_scheme_id = self.env.ref('ncollection_payroll_uae.' + scheme)
        slip = self.env['hr.payslip'].create({
            'employee_id': emp.id, 'contract_id': emp.version_id.id, 'struct_id': self.structure_ae.id,
            'date_from': self.period[0], 'date_to': self.period[1]})
        slip.compute_sheet()
        return slip

    def test_ae06_citizens_have_a_pension_and_no_gratuity(self):
        slip = self._citizen(10000.0, nc_housing_allowance=5000.0)
        self.assertEqual(self._line(slip, 'INS_EE'), -1650.0)              # 15 000 x 11 %
        self.assertEqual(self._line(slip, 'INS_ER'), 1875.0)               # 15 000 x (15 % - 2.5 %)
        self.assertEqual(self._line(slip, 'AE_GRATUITY'), 0.0)
        self.assertEqual(self._line(slip, 'NET'), 13350.0)
        self.assertEqual(self._line(self._citizen(20000.0), 'INS_ER'), 3000.0)      # no support from 20 000 on
        self.assertEqual(self._line(self._citizen(90000.0), 'INS_EE'), -7700.0)     # limit 70 000
        old = self._citizen(10000.0, 'scheme_gpssa99')
        self.assertEqual((self._line(old, 'INS_EE'), self._line(old, 'INS_ER')), (-500.0, 1250.0))
        self.assertEqual(self._line(old, 'AE_GRATUITY'), 0.0)

    def test_ae07_foreign_employees_have_a_gratuity_and_no_pension(self):
        slip = self._final_slip(date(2023, 12, 1), date(2026, 11, 30))
        slip.employee_id.country_id = self.env.ref('base.in')
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'INS_EE'), 0.0)
        self.assertGreater(self._line(slip, 'AE_GRATUITY'), 0.0)
        self.assertEqual(self._line(slip, 'EOS'), 0.0, 'paid once, by its own rule')
        slip.contract_id.write({'nc_eos_scheme': 'company', 'nc_eos_days': 30})
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'AE_GRATUITY'), 0.0)
        self.assertAlmostEqual(self._line(slip, 'EOS'), round(1096 / 365 * 10000, 2), 2)
        slip.contract_id.nc_eos_scheme = 'none'
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'EOS') + self._line(slip, 'AE_GRATUITY'), 0.0)

    def test_ae08_provision_before_the_first_year(self):
        self.company.nc_provision_eos = True
        slip = self._final_slip(date(2026, 3, 1), date(2027, 12, 31))
        slip.write({'date_from': self.period[0], 'date_to': self.period[1]})
        slip.compute_sheet()
        self.assertAlmostEqual(self._line(slip, 'EOS_PROVISION'), 30 / 365 * 21 * 10000 / 30, 1)
        self.assertEqual(self._line(slip, 'AE_GRATUITY'), 0.0)
        self.assertNotIn('EOS_PROVISION', slip.line_ids.filtered('appears_on_payslip').mapped('code'))
