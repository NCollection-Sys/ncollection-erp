# -*- coding: utf-8 -*-
"""UAE end-of-service gratuity (private sector, Federal Decree-Law No. 33 of 2021, Article 51).

  service < AE_GRAT_MIN_YEARS (1)                 -> nothing
  first AE_GRAT_TIER_YEARS (5) years              -> AE_GRAT_DAYS_1 (21) days of BASIC wage per year
  each year beyond                                -> AE_GRAT_DAYS_2 (30) days per year
  fractions of a year                             -> pro rata (days of service / 365)
  total                                           -> capped at AE_GRAT_CAP_YEARS (2) years of basic wage
  daily wage                                      -> basic / AE_GRAT_DAY_DIVISOR (30)

Unpaid leave is not service (Art. 51(4)). Citizens covered by a pension scheme (GPSSA) get no gratuity.

Every figure is a dated parameter (Payroll > Configuration > Payroll Parameters) and is shipped UNVERIFIED: a batch
using it cannot be approved until a payroll manager has checked it against the official text. NOT covered:
limited/unlimited contract transitions, Article 51 deductions owed by the employee, pensions of other GCC nationals,
the DEWS savings scheme. See docs/markdown/PAYROLL.md.
"""
from odoo import api, models


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    @api.model
    def _nc_eos_local(self, version, years, param, optional, accrual):
        if version.company_id.country_id.code != 'AE':
            return super()._nc_eos_local(version, years, param, optional, accrual)
        if self.env['ncollection.payroll.insurance.scheme']._nc_for(version).code in ('AE_GPSSA', 'AE_GPSSA99'):
            return 0.0
        if not years or (not accrual and years < param('AE_GRAT_MIN_YEARS', 'AE')):
            return 0.0
        daily, tier = version.wage / param('AE_GRAT_DAY_DIVISOR', 'AE'), param('AE_GRAT_TIER_YEARS', 'AE')
        amount = (min(years, tier) * param('AE_GRAT_DAYS_1', 'AE')
                  + max(years - tier, 0.0) * param('AE_GRAT_DAYS_2', 'AE')) * daily
        return min(amount, param('AE_GRAT_CAP_YEARS', 'AE') * 12 * version.wage)

    def _nc_eos_has_own_rule(self, version):
        if version.nc_eos_scheme == 'law' and version.company_id.country_id.code == 'AE' \
                and 'AE_GRATUITY' in self._get_salary_rules().mapped('code'):
            return True
        return super()._nc_eos_has_own_rule(version)

    def get_payroll_dict(self, contracts):
        res = super().get_payroll_dict(contracts)
        param, version, final = res['param'], self.contract_id.sudo(), self._nc_contract_end()
        optional = self._nc_optional(param, self.date_to)

        def uae_gratuity():     # a closure: no attribute leads to the payslip
            if not final or version.nc_eos_scheme != 'law':
                return 0.0
            return self._nc_eos_amount(version, final, param, optional)
        res['uae_gratuity'] = uae_gratuity
        return res


class PayrollBalanceWizard(models.TransientModel):
    _inherit = 'ncollection.payroll.balance.wizard'

    @api.model
    def _nc_benefit_codes(self):
        return super()._nc_benefit_codes() + ('AE_GRATUITY',)


class PayrollSettings(models.TransientModel):
    _inherit = 'ncollection.payroll.settings'

    @api.model
    def _nc_provision_rules(self):
        rules = super()._nc_provision_rules()
        provision, payout = rules['eos']
        rules['eos'] = (provision, payout | self.env.ref('ncollection_payroll_uae.rule_gratuity'))
        return rules
