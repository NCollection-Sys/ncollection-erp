# -*- coding: utf-8 -*-
"""Social insurance / pension of any country: a SCHEME is a record, its figures are dated payroll parameters.

A scheme with the code ``EG_SI`` reads, for the payslip's period:
  EG_SI_EE / EG_SI_ER       the employee's and the employer's share of the insured wage (0.11 = 11 %)
  EG_SI_MIN / EG_SI_MAX     limits of the insured wage                                      (optional)
  EG_SI_SUPPORT             part of the employer's share the state pays                     (optional)
  EG_SI_SUPPORT_BELOW       the state pays it only for an insured wage below this           (optional)
Adding a country is adding a scheme and its parameters: no code. The insured wage is the amount registered on the
contract when there is one, otherwise it follows the scheme's basis."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PayrollInsuranceScheme(models.Model):
    _name = 'ncollection.payroll.insurance.scheme'
    _description = 'Social insurance scheme'
    _order = 'country_code, sequence, id'

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    country_code = fields.Char('Country', required=True, index=True, help="ISO country code, e.g. AE, EG, SA.")
    code = fields.Char(required=True, help="Beginning of the codes of its payroll parameters: <code>_EE, <code>_ER, "
                                           "<code>_MIN, <code>_MAX.")
    applies_to = fields.Selection(
        [('all', 'Every employee'), ('nationals', 'Citizens of the country'), ('foreigners', 'Foreign employees'),
         ('manual', 'Only when chosen on the contract')], required=True, default='manual', string='Applies to')
    wage_basis = fields.Selection(
        [('paid', 'Basic salary and allowances paid in the month'),
         ('contract', 'Basic salary and contract allowances'),
         ('basic_housing', 'Basic salary and housing allowance'), ('basic', 'Basic salary')],
        required=True, default='contract', string='Insured wage',
        help="Used when no insured wage is registered on the contract.")
    note = fields.Text()

    _code_unique = models.Constraint('unique(code)', 'This scheme code is already used.')

    @api.constrains('country_code', 'code')
    def _check_codes(self):
        for scheme in self:
            if not (scheme.country_code or '').isalpha() or len(scheme.country_code) != 2 \
                    or scheme.country_code != scheme.country_code.upper():
                raise ValidationError(self.env._("The country is its two-letter code in capitals, e.g. AE."))

    @api.model
    def _nc_for(self, version):
        """The scheme of a contract: none when exempt, the chosen one, else the country's own for this nationality."""
        version = version.sudo()
        if not version or version.nc_insurance_exempt:
            return self.browse()
        if version.nc_insurance_scheme_id:
            return version.nc_insurance_scheme_id
        country = version.company_id.country_id
        kinds = ['all']
        if version.employee_id.country_id:
            kinds.append('nationals' if version.employee_id.country_id == country else 'foreigners')
        return self.sudo().search([('country_code', '=', (country.code or '').upper()),
                                   ('applies_to', 'in', kinds)], limit=1)

    def _nc_insured_wage(self, version, param, optional, paid=0.0):
        self.ensure_one()
        version = version.sudo()
        allowances = version.nc_housing_allowance + version.nc_transport_allowance + version.nc_other_allowance
        wage = version.nc_insurance_wage or {
            'paid': paid, 'contract': version.wage + allowances, 'basic': version.wage,
            'basic_housing': version.wage + version.nc_housing_allowance}[self.wage_basis]
        low, high = optional(self.code + '_MIN', self.country_code), optional(self.code + '_MAX', self.country_code)
        if low:
            wage = max(wage, low)
        return min(wage, high) if high else wage

    def _nc_shares(self, version, param, optional, paid=0.0):
        """(employee share, employer share) as unrounded amounts."""
        self.ensure_one()
        wage = self._nc_insured_wage(version, param, optional, paid)
        employer = param(self.code + '_ER', self.country_code)
        support = optional(self.code + '_SUPPORT', self.country_code)
        if support:
            below = optional(self.code + '_SUPPORT_BELOW', self.country_code)
            if not below or wage < below:
                employer -= support
        return wage * param(self.code + '_EE', self.country_code), wage * max(employer, 0.0)
