# -*- coding: utf-8 -*-
"""Egypt: social insurance and salary income tax, every figure a dated parameter (shipped UNVERIFIED).

Social insurance (Law 148/2019): insurable wage = BASIC + ALW of the month, clamped to [EG_SI_MIN, EG_SI_MAX];
employee share EG_SI_EE, employer share EG_SI_ER (a company contribution, not deducted from net).

Salary tax (Law 91/2005 as amended by Law 7/2024): annual taxable = 12 x (gross - employee insurance) - EG_TAX_EXEMPT.
Progressive bands EG_TAX_B<i>_UPTO / EG_TAX_B<i>_RATE (i = 1..EG_TAX_BANDS; the last band has no upper limit).
Phase-out of the lower bands: when annual taxable exceeds EG_TAX_P<k>_FROM (k = 1..EG_TAX_PHASES), the lowest k+1
bands are all taxed at the rate of band k+1 (e.g. above 600 000 the 0 % band is taxed at 10 %). Monthly tax = annual
tax / 12. NOT covered: the separate treatment of bonuses, exempt allowances, the martyrs' fund levy, end-of-year
settlement, part-month joiners. See docs/markdown/PAYROLL.md.
"""
from odoo import models


def _egypt_functions(slip, p, cat):
    """The Egypt helpers as closures: a salary rule sees only functions returning floats, no attribute leading to the
    payslip, its env or sudo (safe_eval blocks only dunder names)."""
    rnd = slip.company_id.currency_id.round

    def insurable_wage():
        gross = cat.BASIC + cat.ALW
        return min(max(gross, p('EG_SI_MIN', 'EG')), p('EG_SI_MAX', 'EG'))

    def employee_insurance():
        return rnd(insurable_wage() * p('EG_SI_EE', 'EG'))

    def employer_insurance():
        return rnd(insurable_wage() * p('EG_SI_ER', 'EG'))

    def annual_tax(taxable):
        count = int(p('EG_TAX_BANDS', 'EG'))
        bands = [(p('EG_TAX_B%d_UPTO' % i, 'EG') if i < count else float('inf'), p('EG_TAX_B%d_RATE' % i, 'EG'))
                 for i in range(1, count + 1)]
        merged = 0
        for k in range(1, int(p('EG_TAX_PHASES', 'EG')) + 1):
            if taxable > p('EG_TAX_P%d_FROM' % k, 'EG'):
                merged = k
        if merged:
            rate = bands[merged][1]
            bands = [(upto, rate if i <= merged else r) for i, (upto, r) in enumerate(bands)]
        tax, lower = 0.0, 0.0
        for upto, rate in bands:
            if taxable <= lower:
                break
            tax += (min(taxable, upto) - lower) * rate
            lower = upto
        return tax

    def monthly_tax():
        gross = cat.BASIC + cat.ALW
        annual = 12 * (gross - employee_insurance()) - p('EG_TAX_EXEMPT', 'EG')
        if annual <= 0:
            return 0.0
        return rnd(annual_tax(annual) / 12)

    return {'egypt_employee_insurance': employee_insurance, 'egypt_employer_insurance': employer_insurance,
            'egypt_monthly_tax': monthly_tax}


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    def _get_baselocaldict(self, contracts):
        localdict = super()._get_baselocaldict(contracts)
        params = localdict['payroll'].dict.get('param') if hasattr(localdict['payroll'], 'dict') else None
        if params is not None:
            localdict['payroll'].dict.update(_egypt_functions(self, params, localdict['categories']))
        return localdict
