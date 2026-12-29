# -*- coding: utf-8 -*-
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import RedirectWarning, ValidationError
from odoo.tools.misc import format_date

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

    @api.constrains('employee_id', 'contract_date_start', 'contract_date_end')
    def _check_dates(self):
        """Odoo refuses two contracts over the same days without saying where the other one is: it sits on another
        dated record of the same employee, so changing the dates by guess never helps. Name it and open it."""
        try:
            return super()._check_dates()
        except ValidationError:
            other = self._nc_overlapping_contract()
            if not other or not self.env.user.has_group('hr.group_hr_manager'):
                raise
            values = {'name': other.employee_id.display_name, 'record': format_date(self.env, other.date_version),
                      'start': format_date(self.env, other.contract_date_start),
                      'end': format_date(self.env, other.contract_date_end)}
            if other.contract_date_end:
                message = self.env._(
                    "%(name)s already has a contract from %(start)s to %(end)s, on the employee record dated "
                    "%(record)s. To change that contract, open it. For a second contract, choose dates outside "
                    "that period.", **values)
            else:
                message = self.env._(
                    "%(name)s already has a contract from %(start)s without an end date, on the employee record "
                    "dated %(record)s. To change that contract, open it. For a second contract, give the first one "
                    "an end date.", **values)
            raise RedirectWarning(message, {
                'type': 'ir.actions.act_window', 'name': other.employee_id.display_name, 'res_model': 'hr.employee',
                'res_id': other.employee_id.id, 'views': [(False, 'form')], 'context': {'version_id': other.id},
            }, self.env._('Open the existing contract')) from None

    def _nc_overlapping_contract(self):
        """The first other contract of the same employee over the days of one of these."""
        for version in self.sudo().filtered(lambda v: v.active and v.employee_id and v.contract_date_start):
            start, end = version.contract_date_start, version.contract_date_end or date.max
            for other in self.sudo().search([
                    ('id', 'not in', self.ids), ('employee_id', '=', version.employee_id.id),
                    ('contract_date_start', '!=', False)], order='contract_date_start'):
                period = (other.contract_date_start, other.contract_date_end or date.max)
                if period != (start, end) and period[0] <= end and start <= period[1]:
                    return other
        return self.browse()
