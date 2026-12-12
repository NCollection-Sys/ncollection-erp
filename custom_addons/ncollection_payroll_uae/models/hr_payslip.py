# -*- coding: utf-8 -*-
"""UAE end-of-service gratuity (private sector, Federal Decree-Law No. 33 of 2021, Article 51).

  service < AE_GRAT_MIN_YEARS (1)                 -> nothing
  first AE_GRAT_TIER_YEARS (5) years              -> AE_GRAT_DAYS_1 (21) days of BASIC wage per year
  each year beyond                                -> AE_GRAT_DAYS_2 (30) days per year
  fractions of a year                             -> pro rata (days of service / 365)
  total                                           -> capped at AE_GRAT_CAP_YEARS (2) years of basic wage
  daily wage                                      -> basic / AE_GRAT_DAY_DIVISOR (30)

Every figure is a dated parameter (Payroll > Configuration > Payroll Parameters) and is shipped UNVERIFIED: a batch
using it cannot be approved until a payroll manager has checked it against the official text. NOT covered: unpaid
absence excluded from service, limited/unlimited contract transitions, Article 51 deductions owed by the employee,
GPSSA pension for UAE / GCC nationals, the DEWS savings scheme. See docs/markdown/PAYROLL.md.
"""
from odoo import models


class _UAE:
    def __init__(self, slip, param):
        self._slip, self._param = slip, param

    def gratuity(self, contract=None):
        slip = self._slip
        version = contract or slip.contract_id
        start, end = version.contract_date_start, version.contract_date_end or slip.date_to
        if not start or end < start:
            return 0.0
        years = ((end - start).days + 1) / 365.0
        p = self._param
        if years < p('AE_GRAT_MIN_YEARS', 'AE'):
            return 0.0
        daily = version.wage / p('AE_GRAT_DAY_DIVISOR', 'AE')
        tier = p('AE_GRAT_TIER_YEARS', 'AE')
        amount = (min(years, tier) * p('AE_GRAT_DAYS_1', 'AE') + max(years - tier, 0.0) * p('AE_GRAT_DAYS_2', 'AE')) \
            * daily
        cap = p('AE_GRAT_CAP_YEARS', 'AE') * 12 * version.wage
        return slip.company_id.currency_id.round(min(amount, cap))


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    def get_payroll_dict(self, contracts):
        res = super().get_payroll_dict(contracts)
        res['uae'] = _UAE(self, res['param'])
        return res
