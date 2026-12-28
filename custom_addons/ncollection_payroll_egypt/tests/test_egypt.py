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

    def test_eg06_insurance_of_2027(self):
        self.period = (date(2027, 1, 1), date(2027, 1, 31))
        slip = self._eg_slip(50000.0)
        self.assertEqual(self._line(slip, 'EG_SI_EE'), -2219.5)      # 19 300 x 11.5 %
        self.assertEqual(self._line(slip, 'EG_SI_ER'), 3715.25)      # 19 300 x 19.25 %
        self.assertEqual(self._line(self._eg_slip(3000.0), 'EG_SI_EE'), -368.0)     # 3 200 x 11.5 %

    def test_eg07_registered_wage_and_not_insured(self):
        slip = self._eg_slip(15000.0)
        slip.contract_id.nc_insurance_wage = 10000.0
        slip.compute_sheet()
        self.assertEqual((self._line(slip, 'EG_SI_EE'), self._line(slip, 'EG_SI_ER')), (-1100.0, 1875.0))
        slip.contract_id.nc_insurance_exempt = True
        slip.compute_sheet()
        self.assertEqual((self._line(slip, 'EG_SI_EE'), self._line(slip, 'EG_SI_ER')), (0.0, 0.0))

    def test_eg08_leave_paid_out_is_taxed_once(self):
        slip = self._eg_slip(10000.0)
        before = {code: self._line(slip, code) for code in ('EG_SI_EE', 'EG_TAX')}
        leave_type = self.env['hr.leave.type'].create({'name': 'Annual (test)', 'company_id': self.company.id,
                                                       'requires_allocation': True, 'request_unit': 'day'})
        allocation = self.env['hr.leave.allocation'].create({
            'name': 'A', 'holiday_status_id': leave_type.id, 'employee_id': slip.employee_id.id, 'number_of_days': 15,
            'date_from': date(2025, 1, 1)})
        if allocation.state != 'validate':
            allocation.action_approve()
        self.company.nc_annual_leave_type_id = leave_type
        slip.contract_id.contract_date_end = date(2026, 11, 30)
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'LEAVE_PAY'), 5000.0)
        self.assertEqual(self._line(slip, 'EG_SI_EE'), before['EG_SI_EE'])
        annual = 12 * (10000 - 1100) - 20000
        extra = band_tax(annual + 5000, BANDS) - band_tax(annual, BANDS)
        self.assertAlmostEqual(self._line(slip, 'EG_TAX'), before['EG_TAX'] - extra, 2)
        self.assertEqual(self._line(slip, 'EOS'), 0.0, 'no general gratuity in Egypt')
