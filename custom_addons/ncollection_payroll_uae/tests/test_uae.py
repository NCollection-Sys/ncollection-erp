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
