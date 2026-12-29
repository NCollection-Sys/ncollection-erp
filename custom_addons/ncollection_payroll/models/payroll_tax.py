# -*- coding: utf-8 -*-
"""Income tax on salaries for any country, from dated payroll parameters (yearly amounts; <CC> = the country).

  <CC>_TAX_BANDS, _TAX_B<i>_UPTO, _TAX_B<i>_RATE      progressive bands; the last one has no limit
  <CC>_TAX_INS                                        1 = the employee's insurance share is taken off first
  <CC>_TAX_EXPENSES, _TAX_EXPENSES_CAP                professional expenses: share of the pay, yearly limit
  <CC>_TAX_EXPENSES_LOW, _TAX_EXPENSES_LOW_UPTO       another share up to this yearly pay
  <CC>_TAX_EXPENSES_NET                               1 = the share is taken after the insurance
  <CC>_TAX_EXEMPT, _TAX_MARRIED, _TAX_CHILD, _TAX_CHILD_MAX   amounts not taxed: everybody, spouse, each child
  <CC>_TAX_FREE_UPTO                                  no tax at all up to this taxable income
  <CC>_TAX_REBATE, _TAX_REBATE_MIN, _TAX_REBATE_MAX   part of the tax given back, with its limits
  <CC>_TAX_LOW_UPTO, _TAX_LOW_FACTOR, _TAX_LOW_MINUS  smoothing just above the free amount: tax x factor - amount
  <CC>_TAX_CREDIT, _TAX_CREDIT_MAX                    taken off the tax for each dependant (spouse and children)
  <CC>_TAX_EXTRA_RATE, _TAX_EXTRA_FROM, _TAX_EXTRA_ALL  a second levy over an amount (ALL = 1: on the whole income)
All but the bands are optional. A country without bands has no income tax. The month is taxed as one twelfth of twelve
such months; a bonus or leave paid out is taxed on top of the year, never multiplied by twelve. Days not paid are not
taxed. The end-of-service benefit is not taxed. NOT covered: exempt allowances, benefits in kind, a yearly settlement.
A country with its own salary-tax rule (Egypt) says so with ``_nc_tax_has_own_rule``."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .hr_version import _PAYROLL

NOT_PAID = ('UNPAID', 'SICK', 'LATE_LEAVE')
ONCE = ('BONUS',)


class HrVersion(models.Model):
    _inherit = 'hr.version'

    nc_tax_exempt = fields.Boolean('Not taxed', groups=_PAYROLL, tracking=True)
    nc_tax_allowance = fields.Monetary('Extra amount not taxed (per year)', groups=_PAYROLL, tracking=True,
                                       help="For this employee only, on top of the amounts of the law.")

    @api.constrains('nc_tax_allowance')
    def _check_nc_tax_allowance(self):
        if self.filtered(lambda version: version.nc_tax_allowance < 0):
            raise ValidationError(self.env._("The amount not taxed cannot be negative."))


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    @api.model
    def _nc_tax_has_own_rule(self, country):
        return False

    @api.model
    def _nc_year_tax(self, version, gross, insurance, value):
        """The tax of a year. ``value('EXEMPT')`` reads <CC>_TAX_EXEMPT, 0.0 when the country has none."""
        version = version.sudo()
        low = value('EXPENSES_LOW_UPTO')
        share = value('EXPENSES_LOW') if low and gross <= low else value('EXPENSES')
        expenses = (gross - insurance if value('EXPENSES_NET') else gross) * share
        cap = value('EXPENSES_CAP')
        expenses = min(expenses, cap) if cap else expenses
        married, children = version.marital == 'married', version.children or 0
        most = value('CHILD_MAX')
        free = (value('EXEMPT') + (value('MARRIED') if married else 0.0) + version.nc_tax_allowance
                + value('CHILD') * (min(children, most) if most else children))
        taxable = max(gross - (insurance if value('INS') else 0.0) - expenses - free, 0.0)
        if not taxable or taxable <= value('FREE_UPTO'):
            return 0.0
        tax, lower, count = 0.0, 0.0, int(value('BANDS'))
        for index in range(1, count + 1):
            upper = value('B%d_UPTO' % index) if index < count else float('inf')
            tax += max(min(taxable, upper) - lower, 0.0) * value('B%d_RATE' % index)
            lower = upper
        if value('REBATE'):
            back = max(tax * value('REBATE'), value('REBATE_MIN'))
            tax -= min(back, value('REBATE_MAX') or back)
            if taxable <= value('LOW_UPTO'):
                tax = tax * value('LOW_FACTOR') - value('LOW_MINUS')
        dependants = children + (1 if married else 0)
        most = value('CREDIT_MAX')
        tax = max(tax - value('CREDIT') * (min(dependants, most) if most else dependants), 0.0)
        above = value('EXTRA_FROM')
        if value('EXTRA_RATE') and taxable > above:
            tax += (taxable if value('EXTRA_ALL') else taxable - above) * value('EXTRA_RATE')
        return tax

    def _nc_tax_function(self, functions, categories, results):
        """A closure for the salary rule: a number, no way back to the payslip."""
        slip, version, country = self, self.contract_id.sudo(), self._nc_law_country()
        rnd, optional = self.company_id.currency_id.round, self._nc_optional(functions['param'], self.date_to)

        def total(codes):
            values = [results.dict[code].dict for code in codes if code in results.dict]
            return sum(row['amount'] * row['quantity'] * row['rate'] / 100.0 for row in values)

        def value(name):
            return optional('%s_TAX_%s' % (country, name), country)

        def income_tax():
            if version.nc_tax_exempt or slip._nc_tax_has_own_rule(country) or not value('BANDS'):
                return 0.0
            paid = categories.BASIC + categories.ALW - categories.EOS_PAY - categories.LEAVE_CASH
            once = total(ONCE) + categories.LEAVE_CASH
            month = max(paid - total(ONCE) + total(NOT_PAID), 0.0)
            insurance = 12 * functions['insurance_employee'](paid)
            regular = slip._nc_year_tax(version, 12 * month, insurance, value)
            tax = regular / 12.0
            if once > 0:
                tax += slip._nc_year_tax(version, 12 * month + once, insurance, value) - regular
            return rnd(tax)
        return income_tax

    def _get_baselocaldict(self, contracts):
        localdict = super()._get_baselocaldict(contracts)
        functions = getattr(localdict['payroll'], 'dict', {})
        if 'param' in functions:
            functions['income_tax'] = self._nc_tax_function(functions, localdict['categories'],
                                                            localdict['result_rules'])
        return localdict


class PayrollSettings(models.TransientModel):
    _inherit = 'ncollection.payroll.settings'

    tax_liability_id = fields.Many2one('account.account', string='Owed to the tax authority (liability)',
                                       domain="[('company_ids', 'in', company_id)]")

    @api.model
    def _nc_tax_rules(self):
        return self.env.ref('ncollection_payroll.rule_income_tax')

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if 'tax_liability_id' in fields_list:
            values['tax_liability_id'] = self._nc_tax_rules().sudo().with_company(
                self.env.company).account_debit[:1].id
        return values

    def _nc_save_insurance_accounts(self):
        super()._nc_save_insurance_accounts()
        if self.tax_liability_id:               # held back from the salary, owed to the authority
            self._nc_check_accounts(self.env['account.account'], self.tax_liability_id)
            self._nc_tax_rules().sudo().with_company(self.company_id).write(
                {'account_debit': self.tax_liability_id.id, 'account_credit': False})


class PayrollParameter(models.Model):
    _inherit = 'ncollection.payroll.parameter'

    @api.model
    def _nc_open(self, xmlid):
        """The list, opened on the country of the company."""
        action = self.env['ir.actions.act_window']._for_xml_id(xmlid)
        action['context'] = {'search_default_country_code': self.env.company.country_id.code or ''}
        return action
