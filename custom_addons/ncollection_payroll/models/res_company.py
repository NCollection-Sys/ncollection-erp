# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_payroll_journal_id = fields.Many2one(
        'account.journal', string='Salary journal', domain="[('type', '=', 'general'), ('company_id', '=', id)]",
        help="Journal of the salary entries of this company. Set explicitly: OCA's default (the first general journal "
             "found) is empty while a company has no chart, which made payslip creation fail.")
    nc_overtime_rate = fields.Float(string='Overtime multiplier', default=1.25,
                                    help="Applied to the hourly wage for validated overtime hours.")
    nc_payroll_month_days = fields.Float(string='Days in a payroll month', default=30.0,
                                         help="Divisor for the daily wage (unpaid leave, hourly rate).")
    nc_payroll_day_hours = fields.Float(string='Hours in a working day', default=8.0)
