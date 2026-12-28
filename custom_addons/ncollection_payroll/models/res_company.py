# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_payroll_journal_id = fields.Many2one(
        'account.journal', string='Salary journal', domain="[('type', '=', 'general'), ('company_id', '=', id)]",
        help="Journal of the salary entries of this company. Set explicitly: OCA's default (the first general journal "
             "found) is empty while a company has no chart, which made payslip creation fail.")
    nc_overtime_source = fields.Selection(
        [('company', 'Rates set here'), ('law', "The country's legal parameters")], string='Overtime rates',
        default='company', required=True,
        help="Legal parameters are dated values under Payroll > Configuration > Payroll Parameters. A batch that uses "
             "one is approved only after a payroll manager has verified it.")
    nc_overtime_rate = fields.Float(string='Overtime multiplier', default=1.25,
                                    help="Applied to the hourly wage for validated overtime hours.")
    nc_overtime_night_rate = fields.Float(string='Night overtime multiplier',
                                          help="0 = the same as the normal overtime multiplier.")
    nc_overtime_rest_rate = fields.Float(string='Rest day and public holiday multiplier',
                                         help="0 = the same as the normal overtime multiplier.")
    nc_night_from = fields.Float(string='Night starts at', default=22.0)
    nc_night_to = fields.Float(string='Night ends at', default=4.0)
    nc_payroll_month_days = fields.Float(string='Days in a payroll month', default=30.0,
                                         help="Divisor for the daily wage (unpaid leave, hourly rate).")
    nc_payroll_day_hours = fields.Float(string='Hours in a working day', default=8.0)

    @api.constrains('nc_overtime_night_rate', 'nc_overtime_rest_rate', 'nc_night_from', 'nc_night_to')
    def _check_nc_overtime(self):
        for company in self:
            if company.nc_overtime_night_rate < 0 or company.nc_overtime_rest_rate < 0:
                raise ValidationError(self.env._("An overtime multiplier cannot be negative."))
            if not (0 <= company.nc_night_from <= 24 and 0 <= company.nc_night_to <= 24):
                raise ValidationError(self.env._("The night hours are between 0 and 24."))
