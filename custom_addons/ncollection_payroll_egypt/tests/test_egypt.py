# -*- coding: utf-8 -*-
"""Egypt worked examples (synthetic). Expected figures are computed by hand from the formula in the module docstring
with the shipped parameter values: they prove the implementation of that formula, not legal correctness."""
from datetime import date

from odoo.addons.ncollection_payroll.tests.common import PayrollCase
from odoo.tests import tagged


def band_tax(annual, bands):
    tax, lower = 0.0, 0.0
    for upto, rate in bands:
        if annual <= lower:
            break
        tax += (min(annual, upto) - lower) * rate
        lower = upto
    return tax


BANDS = [(40000, 0), (55000, .10), (70000, .15), (200000, .20), (400000, .225), (1200000, .25), (float('inf'), .275)]


@tagged('post_install', '-at_install', 'nc_payroll')
class TestEgyptPayroll(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.country_id = cls.env.ref('base.eg')
        cls.structure_eg = cls.env.ref('ncollection_payroll_egypt.structure_egypt')
        cls.structure_eg.company_id = cls.company

    def _eg_slip(self, wage):
        emp = self.env['hr.employee'].create({'name': 'Egypt employee (test)'})
        emp.version_id.write({'contract_date_start': date(2025, 1, 1), 'wage': wage,
                              'struct_id': self.structure_eg.id})
        slip = self.env['hr.payslip'].create({
            'employee_id': emp.id, 'contract_id': emp.version_id.id, 'struct_id': self.structure_eg.id,
            'date_from': self.period[0], 'date_to': self.period[1]})
        slip.compute_sheet()
        return slip

    def test_eg01_insurance_clamped(self):
        low, mid, high = self._eg_slip(2000.0), self._eg_slip(10000.0), self._eg_slip(50000.0)
        self.assertEqual(self._line(low, 'EG_SI_EE'), -297.0)        # 2 700 x 11 %
        self.assertEqual(self._line(mid, 'EG_SI_EE'), -1100.0)
        self.assertEqual(self._line(high, 'EG_SI_EE'), -1837.0)      # 16 700 x 11 %
        self.assertEqual(self._line(high, 'EG_SI_ER'), 3131.25)      # 16 700 x 18.75 %

    def test_eg02_tax_normal_bands(self):
        slip = self._eg_slip(10000.0)
        annual = 12 * (10000 - 1100) - 20000                          # 86 800
        self.assertAlmostEqual(self._line(slip, 'EG_TAX'), -round(band_tax(annual, BANDS) / 12, 2), places=2)
        self.assertAlmostEqual(self._line(slip, 'NET'), 10000 - 1100 - round(band_tax(annual, BANDS) / 12, 2),
                               places=2)

    def test_eg03_tax_phase_out(self):
        slip = self._eg_slip(60000.0)                                 # annual taxable 677 956 -> first phase
        annual = 12 * (60000 - 1837) - 20000
        merged = [(u, .10 if i <= 1 else r) for i, (u, r) in enumerate(BANDS)]
        self.assertAlmostEqual(self._line(slip, 'EG_TAX'), -round(band_tax(annual, merged) / 12, 2), places=2)

    def test_eg04_tax_top_phase(self):
        slip = self._eg_slip(150000.0)                                # annual > 1 200 000 -> 25 % up to 1.2 M
        annual = 12 * (150000 - 1837) - 20000
        expected = 1200000 * .25 + (annual - 1200000) * .275
        self.assertAlmostEqual(self._line(slip, 'EG_TAX'), -round(expected / 12, 2), places=2)

    def test_eg05_employer_share_not_in_net_and_params_tracked(self):
        slip = self._eg_slip(10000.0)
        annual = 12 * (10000 - 1100) - 20000
        self.assertAlmostEqual(self._line(slip, 'NET'), 10000 - 1100 - round(band_tax(annual, BANDS) / 12, 2),
                               places=2)
        codes = set(slip.nc_parameter_ids.mapped('code'))
        self.assertTrue({'EG_SI_EE', 'EG_SI_ER', 'EG_TAX_EXEMPT', 'EG_TAX_B1_RATE'} <= codes)
        self.assertTrue(slip.nc_unverified_parameters)
