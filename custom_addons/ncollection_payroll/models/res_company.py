# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_payroll_journal_id = fields.Many2one(
        'account.journal', string='Salary journal', domain="[('type', '=', 'general'), ('company_id', '=', id)]",
        help="Journal of the salary entries of this company. Set explicitly: OCA's default (the first general journal "
             "found) is empty while a company has no chart, which made payslip creation fail.")
    nc_payroll_second_approver = fields.Boolean(
        string='A second person approves',
        help="Whoever submits a batch or a loan cannot approve it, the person who entered a legal figure cannot verify "
             "it, and a payslip is confirmed only through an approved batch. Off: one payroll manager does it all.")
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

    nc_part_month = fields.Selection(
        [('calendar', 'By the calendar days of the month'), ('working', 'By the working days of the month'),
         ('thirty', 'One thirtieth for each day worked'), ('full', 'Always pay the whole month')],
        string='Part of a month', default='calendar', required=True,
        help="How a month is paid when a contract starts or ends inside it, or the salary changes inside it.")
    nc_late_leave = fields.Boolean(
        string='Settle late leave on the next payslip',
        help="Unpaid or sick leave validated (or refused) after its month was confirmed is taken from, or given back "
             "on, the next payslip.")
    nc_late_leave_user_id = fields.Many2one('res.users', string='Person to tell about late leave')

    # ------------------------------------------------------------------ calendar and notices
    nc_payroll_closing_day = fields.Integer(string='Payroll closing day',
                                            help="Day of the month the payroll is closed; 31 = the last day. "
                                                 "0 = none.")
    nc_payroll_first_month = fields.Date(string='First payroll month',
                                         help="Payslips of earlier months are reported on the dashboard.")
    nc_contract_notice_days = fields.Integer(string='Contract expiry notice (days)', default=60)
    nc_papers_notice_days = fields.Integer(string='Work permit and visa expiry notice (days)', default=60)
    # ------------------------------------------------------------------ end of service and leave
    nc_provision_eos = fields.Boolean(string='Set aside end of service every month')
    nc_provision_leave = fields.Boolean(string='Set aside annual leave every month')
    nc_annual_leave_type_id = fields.Many2one(
        'hr.leave.type', string='Annual leave type',
        help="The days left of this type are paid on the last payslip. Empty = they are not paid by the payroll.")
    nc_annual_leave_days = fields.Float(string='Annual leave (days per year)')
    nc_leave_pay_basis = fields.Selection(
        [('basic', 'Basic salary'), ('full', 'Basic salary and allowances')], string='A leave day is paid on',
        default='basic', required=True)
    nc_leave_month_days = fields.Float(
        string='Leave days in a month', default=30.0,
        help="Divisor for the value of one day of leave: 30 when leave is counted in calendar days, the number of "
             "working days of a month (for example 22 or 26) when it is counted in working days.")
    nc_payslip_leave_balance = fields.Boolean(string='Print the leave balance on the payslip')

    @api.constrains('nc_payroll_closing_day', 'nc_contract_notice_days', 'nc_papers_notice_days',
                    'nc_annual_leave_days', 'nc_leave_month_days')
    def _check_nc_payroll_numbers(self):
        for company in self:
            if not 0 <= company.nc_payroll_closing_day <= 31:
                raise ValidationError(self.env._("The closing day is between 1 and 31, or 0 for none."))
            if min(company.nc_contract_notice_days, company.nc_papers_notice_days, company.nc_annual_leave_days) < 0:
                raise ValidationError(self.env._("Notice days and leave days cannot be negative."))
            if company.nc_leave_month_days <= 0:
                raise ValidationError(self.env._("The leave days in a month are more than zero."))

    @api.constrains('nc_overtime_night_rate', 'nc_overtime_rest_rate', 'nc_night_from', 'nc_night_to')
    def _check_nc_overtime(self):
        for company in self:
            if company.nc_overtime_night_rate < 0 or company.nc_overtime_rest_rate < 0:
                raise ValidationError(self.env._("An overtime multiplier cannot be negative."))
            if not (0 <= company.nc_night_from <= 24 and 0 <= company.nc_night_to <= 24):
                raise ValidationError(self.env._("The night hours are between 0 and 24."))
