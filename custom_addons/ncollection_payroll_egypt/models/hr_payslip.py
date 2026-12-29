# -*- coding: utf-8 -*-
"""Egypt: social insurance and salary income tax, every figure a dated parameter (shipped UNVERIFIED).

Social insurance (Law 148/2019): insurable wage = BASIC + ALW of the month, clamped to [EG_SI_MIN, EG_SI_MAX];
employee share EG_SI_EE, employer share EG_SI_ER (a company contribution, not deducted from net).

Salary tax (Law 91/2005 as amended by Law 7/2024): annual taxable = 12 x (gross - employee insurance) - EG_TAX_EXEMPT.
Progressive bands EG_TAX_B<i>_UPTO / EG_TAX_B<i>_RATE (i = 1..EG_TAX_BANDS; the last band has no upper limit).
Phase-out of the lower bands: when annual taxable exceeds EG_TAX_P<k>_FROM (k = 1..EG_TAX_PHASES), the lowest k+1
bands are all taxed at the rate of band k+1 (e.g. above 600 000 the 0 % band is taxed at 10 %). Monthly tax = annual
tax / 12. The insured wage is the one registered on the contract when there is one; an employee marked "Not insured"
has no insurance. Leave paid out when leaving is taxed once, on top of the year; the end-of-service benefit is neither
insured nor taxed (to confirm for the company's own benefit).
NOT covered: the separate treatment of bonuses, exempt allowances, the martyrs' fund levy, end-of-year settlement,
part-month joiners. See docs/markdown/PAYROLL.md.
"""
from odoo import models


def _egypt_functions(slip, p, cat, employee_share, employer_share, results):
    """The Egypt helpers as closures: a salary rule sees only functions returning floats, no attribute leading to the
    payslip, its env or sudo (safe_eval blocks only dunder names)."""
    rnd = slip.company_id.currency_id.round

    def pay():
        """Pay of the month: without the end-of-service benefit and the leave paid out."""
        return cat.BASIC + cat.ALW - cat.EOS_PAY - cat.LEAVE_CASH

    def not_paid():
        """Unpaid days and sick days without pay (a negative amount): not earned, so not taxed."""
        rows = [results.dict[code].dict for code in ('UNPAID', 'SICK', 'LATE_LEAVE') if code in results.dict]
        return sum(row['amount'] * row['quantity'] * row['rate'] / 100.0 for row in rows)

    def employee_insurance():
        return employee_share(pay(), 'EG_SI')

    def employer_insurance():
        return employer_share(pay(), 'EG_SI')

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
        annual = 12 * (pay() + not_paid() - employee_insurance()) - p('EG_TAX_EXEMPT', 'EG')
        regular = annual_tax(max(annual, 0.0))
        tax = regular / 12
        if cat.LEAVE_CASH:      # paid once: taxed on top of the year, never multiplied by twelve
            tax += annual_tax(max(annual + cat.LEAVE_CASH, 0.0)) - regular
        return rnd(tax)

    return {'egypt_employee_insurance': employee_insurance, 'egypt_employer_insurance': employer_insurance,
            'egypt_monthly_tax': monthly_tax}


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    def _nc_tax_has_own_rule(self, country):
        return country == 'EG' or super()._nc_tax_has_own_rule(country)

    def _get_baselocaldict(self, contracts):
        localdict = super()._get_baselocaldict(contracts)
        params = localdict['payroll'].dict.get('param') if hasattr(localdict['payroll'], 'dict') else None
        if params is not None:
            functions = localdict['payroll'].dict
            functions.update(_egypt_functions(self, params, localdict['categories'], functions['insurance_employee'],
                                              functions['insurance_employer'], localdict['result_rules']))
        return localdict


class PayrollSettings(models.TransientModel):
    _inherit = 'ncollection.payroll.settings'

    def _nc_insurance_rules(self):
        employee, employer = super()._nc_insurance_rules()
        return (employee | self.env.ref('ncollection_payroll_egypt.rule_si_ee'),
                employer | self.env.ref('ncollection_payroll_egypt.rule_si_er'))
