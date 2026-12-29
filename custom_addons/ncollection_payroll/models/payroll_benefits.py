# -*- coding: utf-8 -*-
"""End of service, leave paid out, and what a company sets aside every month for both.

End of service of a contract (``nc_eos_scheme``):
  company  a benefit the company chose: ``nc_eos_days`` days of basic salary per year of service
  law      the law of the company's country, from its dated parameters (nothing when the country has none):
             <CC>_EOS_TIERS, <CC>_EOS_T<i>_YEARS (length of the tier; the last one is open), <CC>_EOS_T<i>_DAYS
             <CC>_EOS_MIN_YEARS, <CC>_EOS_CAP_MONTHS, <CC>_EOS_FULL_WAGE (1 = basic salary and allowances)
             <CC>_EOS_FOREIGN_ONLY (1 = citizens have a pension instead)
             <CC>_EOS_RESIGN_TIERS, <CC>_EOS_R<i>_YEARS (from this service on), <CC>_EOS_R<i>_SHARE   all optional
           a localization may compute it itself (``_nc_eos_local``: the UAE)
  none     not entitled
Unpaid leave is not service. The benefit is paid on the payslip that contains the end of the contract.

Provisions (off until a payroll manager turns them on): each month books the growth of the end-of-service benefit
during the month, and one twelfth of the yearly leave. The payslip that pays the benefit takes it from the same
liability account, so nothing is expensed twice (Payroll Settings sets both sides)."""
from datetime import timedelta

from odoo import api, fields, models

DAY = timedelta(days=1)


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_currency_id = fields.Many2one(related='company_id.currency_id')
    nc_gross_amount = fields.Monetary('Gross salary', compute='_compute_nc_amounts', store=True,
                                      currency_field='nc_currency_id')
    nc_net_amount = fields.Monetary('Net salary', compute='_compute_nc_amounts', store=True,
                                    currency_field='nc_currency_id')
    nc_company_cost = fields.Monetary('Cost to the company', compute='_compute_nc_amounts', store=True,
                                      currency_field='nc_currency_id',
                                      help="Gross salary, the employer's insurance share and the provisions, without "
                                           "the days not paid and what the provisions already carried.")

    # where the employee worked when the payslip was made: a later move does not rewrite the reports
    nc_department_id = fields.Many2one('hr.department', string='Department', compute='_compute_nc_place', store=True,
                                       index=True)
    nc_job_id = fields.Many2one('hr.job', string='Job position', compute='_compute_nc_place', store=True)

    @api.depends('contract_id', 'employee_id')
    def _compute_nc_place(self):
        for slip in self:
            version = (slip.contract_id or slip.employee_id.version_id).sudo()
            slip.nc_department_id, slip.nc_job_id = version.department_id, version.job_id

    @api.depends('line_ids.total', 'line_ids.code', 'line_ids.category_id')
    def _compute_nc_amounts(self):
        for slip in self:
            def total(match, lines=slip.line_ids):
                return sum(lines.filtered(match).mapped('total'))
            gross = total(lambda ln: ln.code == 'GROSS')
            slip.nc_gross_amount = gross
            slip.nc_net_amount = total(lambda ln: ln.code == 'NET')
            company = slip.company_id.sudo()
            # what is not worked is not paid; what a provision already carried is not a cost a second time
            provided = [code for code, active in (('EOS_PAY', company.nc_provision_eos),
                                                  ('LEAVE_CASH', company.nc_provision_leave)) if active]
            slip.nc_company_cost = (
                gross + total(lambda ln: ln.category_id.code == 'COMP' or ln.code in ('UNPAID', 'SICK'))
                - total(lambda ln: ln.category_id.code in provided))

    # ------------------------------------------------------------------ parameters
    @api.model
    def _nc_optional(self, param, on_date):
        """``optional('CODE', 'AE')``: 0.0 when the country has no such parameter; an existing one is read through
        ``param`` and so recorded as used."""
        Param = self.env['ncollection.payroll.parameter'].sudo()

        def optional(code, country):
            exists = Param.search_count([('country_code', '=', country), ('code', '=', code),
                                         ('date_from', '<=', on_date)], limit=1)
            return param(code, country) if exists else 0.0
        return optional

    # ------------------------------------------------------------------ end of service
    @api.model
    def _nc_service_years(self, version, until):
        """Years (365 days) of service up to ``until`` included, unpaid leave taken out."""
        version = version.sudo()
        start = version.contract_date_start
        if not start or until < start:
            return 0.0
        absent = {}
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', '=', version.employee_id.id), ('state', '=', 'validate'),
                ('holiday_status_id.unpaid', '=', True), ('request_date_from', '<=', until),
                ('request_date_to', '>=', start)]):
            single = leave.request_date_from == leave.request_date_to
            part = min(leave.number_of_days, 1.0) if single and leave.number_of_days else 1.0
            day = max(leave.request_date_from, start)
            while day <= min(leave.request_date_to, until):
                absent[day] = min(absent.get(day, 0.0) + part, 1.0)
                day += DAY
        return max((until - start).days + 1 - sum(absent.values()), 0.0) / 365.0

    @api.model
    def _nc_eos_tiers(self, version, years, param, optional, accrual):
        """The country's benefit from its generic parameters."""
        country = (version.company_id.country_id.code or '').upper()
        prefix = country + '_EOS_'
        count = int(optional(prefix + 'TIERS', country))
        if not count or (not accrual and years < optional(prefix + 'MIN_YEARS', country)):
            return 0.0
        citizen = version.employee_id.country_id == version.company_id.country_id
        if citizen and optional(prefix + 'FOREIGN_ONLY', country):
            return 0.0
        wage = version.wage
        if optional(prefix + 'FULL_WAGE', country):
            wage += version.nc_housing_allowance + version.nc_transport_allowance + version.nc_other_allowance
        days, lower = 0.0, 0.0
        for index in range(1, count + 1):
            upper = lower + param('%sT%d_YEARS' % (prefix, index), country) if index < count else float('inf')
            days += max(min(years, upper) - lower, 0.0) * param('%sT%d_DAYS' % (prefix, index), country)
            lower = upper
        amount = days * wage / 30.0
        cap = optional(prefix + 'CAP_MONTHS', country)
        if cap:
            amount = min(amount, cap * wage)
        steps = int(optional(prefix + 'RESIGN_TIERS', country))
        resigned = self.env.ref('hr.departure_resigned', raise_if_not_found=False)
        if steps and not accrual and resigned and version.employee_id.departure_reason_id == resigned:
            share = 0.0
            for index in range(1, steps + 1):
                if years >= param('%sR%d_YEARS' % (prefix, index), country):
                    share = param('%sR%d_SHARE' % (prefix, index), country)
            amount *= share
        return amount

    @api.model
    def _nc_eos_local(self, version, years, param, optional, accrual):
        """A localization that computes its benefit itself returns an amount; None = the generic parameters."""
        return None

    @api.model
    def _nc_eos_amount(self, version, until, param, optional, accrual=False):
        """The benefit earned up to ``until``. ``accrual``: for the books, before the minimum service is reached."""
        version = version.sudo()
        if not version or version.nc_eos_scheme == 'none':
            return 0.0
        years = self._nc_service_years(version, until)
        if version.nc_eos_scheme == 'company':
            amount = years * version.nc_eos_days * version.wage / 30.0
        else:
            amount = self._nc_eos_local(version, years, param, optional, accrual)
            if amount is None:
                amount = self._nc_eos_tiers(version, years, param, optional, accrual)
        return version.company_id.currency_id.round(amount)

    def _nc_eos_has_own_rule(self, version):
        """True when a localization's own salary rule pays this benefit (the EOS rule then stays silent)."""
        return False

    # ------------------------------------------------------------------ leave
    @api.model
    def _nc_leave_day_value(self, version):
        version, company = version.sudo(), version.sudo().company_id
        wage = version.wage
        if company.nc_leave_pay_basis == 'full':
            wage += version.nc_housing_allowance + version.nc_transport_allowance + version.nc_other_allowance
        return wage / (company.nc_leave_month_days or 30.0)

    @api.model
    def _nc_leave_balance(self, version, on_date):
        """Days of annual leave left (validated only), 0 without an annual leave type on the company."""
        version = version.sudo()
        leave_type, employee = version.company_id.nc_annual_leave_type_id, version.employee_id
        if not leave_type or not employee:
            return 0.0
        data = leave_type.with_company(version.company_id).get_allocation_data(employee, on_date).get(employee)
        left = data[0][1]['remaining_leaves'] if data else 0.0
        if leave_type.request_unit == 'hour':
            left /= version.company_id.nc_payroll_day_hours or 8.0
        return max(left, 0.0)

    # ------------------------------------------------------------------ this payslip
    def _nc_contract_end(self):
        """The end of the contract when this payslip contains it: the final payslip."""
        end = self.contract_id.sudo().contract_date_end
        return end if end and self.date_from <= end <= self.date_to else False

    def _nc_benefit_functions(self, param):
        """Closures for the salary rules: numbers only, no way back to the payslip."""
        slip, version, company = self, self.contract_id.sudo(), self.company_id
        rnd, optional = company.currency_id.round, self._nc_optional(param, self.date_to)
        final = self._nc_contract_end()
        first = max(self.date_from, version.contract_date_start or self.date_from)
        last = min(self.date_to, version.contract_date_end or self.date_to)

        def eos_benefit():
            if not final or slip._nc_eos_has_own_rule(version):
                return 0.0
            return slip._nc_eos_amount(version, final, param, optional)

        def eos_provision():
            if not company.nc_provision_eos or last < first:
                return 0.0
            # the last month closes the account to what is really due; a raise is caught up in its first month,
            # because the day before is valued with the contract version of that day
            now = slip._nc_eos_amount(version, last, param, optional, accrual=not final)
            before = version.employee_id._get_version(first - DAY) or version
            return rnd(now - slip._nc_eos_amount(before, first - DAY, param, optional, accrual=True))

        def leave_provision():
            days = version.nc_annual_leave_days or company.nc_annual_leave_days
            if not company.nc_provision_leave or last < first:
                return 0.0
            part = ((last - first).days + 1) / ((slip.date_to - slip.date_from).days + 1)
            return rnd(days / 12.0 * part * slip._nc_leave_day_value(version))

        def leave_pay():
            return rnd(slip._nc_leave_balance(version, final) * slip._nc_leave_day_value(version)) if final else 0.0

        def insurance(share, paid=0.0, code=''):
            Scheme = slip.env['ncollection.payroll.insurance.scheme']
            scheme = Scheme._nc_for(version)
            if code and not scheme and not version.nc_insurance_exempt:
                scheme = Scheme.sudo().search([('code', '=', code)], limit=1)
            return rnd(scheme._nc_shares(
                version, param, optional, paid,
                slip._nc_service_years(version, slip.date_to))[share]) if scheme else 0.0

        return {'eos_benefit': eos_benefit, 'eos_provision': eos_provision, 'leave_provision': leave_provision,
                'leave_pay': leave_pay,
                'insurance_employee': lambda paid=0.0, code='': insurance(0, paid, code),
                'insurance_employer': lambda paid=0.0, code='': insurance(1, paid, code)}

    def get_payroll_dict(self, contracts):
        res = super().get_payroll_dict(contracts)
        res.update(self._nc_benefit_functions(res['param']))
        return res

    def _nc_leave_balance_to_print(self):
        """(leave type, days left) for the printed payslip; empty when the company does not show it."""
        self.ensure_one()
        company = self.company_id.sudo()
        if not company.nc_payslip_leave_balance or not company.nc_annual_leave_type_id:
            return False
        return {'name': company.nc_annual_leave_type_id.name,
                'days': self._nc_leave_balance(self.contract_id, self.date_to)}
