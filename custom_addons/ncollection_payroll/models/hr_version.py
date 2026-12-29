# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError

_PAYROLL = 'payroll.group_payroll_manager,hr.group_hr_manager'   # not every officer (confidentiality)


class HrVersion(models.Model):
    _inherit = 'hr.version'

    # salary components are confidential: payroll / HR managers only (the field-level group is enforced by the ORM)
    nc_housing_allowance = fields.Monetary('Housing allowance', groups=_PAYROLL, tracking=True)
    nc_transport_allowance = fields.Monetary('Transport allowance', groups=_PAYROLL, tracking=True)
    nc_other_allowance = fields.Monetary('Other allowance', groups=_PAYROLL, tracking=True)
    nc_annual_leave_days = fields.Float(
        'Annual leave (days per year)', groups=_PAYROLL, tracking=True,
        help="Used for the monthly leave provision. 0 = the number of days in Payroll Settings.")
    nc_eos_scheme = fields.Selection(
        [('law', "By the law of the company's country"), ('company', 'Company benefit'), ('none', 'Not entitled')],
        string='End of service', default='law', required=True, groups=_PAYROLL, tracking=True)
    nc_eos_days = fields.Float('Days of basic salary per year of service', groups=_PAYROLL, tracking=True)
    nc_insurance_exempt = fields.Boolean('Not insured', groups=_PAYROLL, tracking=True)
    nc_insurance_scheme_id = fields.Many2one(
        'ncollection.payroll.insurance.scheme', 'Insurance scheme', groups=_PAYROLL, tracking=True,
        help="Empty = the scheme of the company's country for the employee's nationality.")
    nc_insurance_wage = fields.Monetary(
        'Insured wage', groups=_PAYROLL, tracking=True,
        help="The monthly wage registered with the insurance authority. 0 = calculated from the salary.")

    @api.constrains('nc_annual_leave_days', 'nc_eos_days', 'nc_insurance_wage')
    def _check_nc_benefits(self):
        for version in self:
            if version.nc_annual_leave_days < 0 or version.nc_eos_days < 0 or version.nc_insurance_wage < 0:
                raise ValidationError(self.env._("Leave days, benefit days and the insured wage cannot be negative."))
