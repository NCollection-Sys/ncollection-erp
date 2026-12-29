# -*- coding: utf-8 -*-
"""Payroll > Configuration > Payroll Settings.

The payroll fields live on res.company, which only a system administrator may write: the people who run payroll in a
tenant (payroll managers) could therefore not choose the salary journal or enter the WPS data. This screen writes a
FIXED list of payroll fields of the CURRENT company for a payroll manager, and nothing else."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class PayrollSettings(models.TransientModel):
    _name = 'ncollection.payroll.settings'
    _description = 'Payroll Settings'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    nc_payroll_journal_id = fields.Many2one('account.journal', string='Salary journal',
                                            domain="[('type', '=', 'general'), ('company_id', '=', company_id)]")
    nc_payroll_second_approver = fields.Boolean(string='A second person approves')
    nc_payroll_month_days = fields.Float(string='Days in a payroll month',
                                         help="Divisor for the daily wage (unpaid leave, hourly rate).")
    nc_payroll_day_hours = fields.Float(string='Hours in a working day')
    nc_overtime_source = fields.Selection(
        [('company', 'Rates set here'), ('law', "The country's legal parameters")], string='Overtime rates',
        required=True, default='company')
    nc_overtime_rate = fields.Float(string='Overtime multiplier')
    nc_overtime_night_rate = fields.Float(string='Night overtime multiplier',
                                          help="0 = the same as the normal overtime multiplier.")
    nc_overtime_rest_rate = fields.Float(string='Rest day and public holiday multiplier',
                                         help="0 = the same as the normal overtime multiplier.")
    nc_night_from = fields.Float(string='Night starts at')
    nc_night_to = fields.Float(string='Night ends at')

    nc_payroll_closing_day = fields.Integer(string='Payroll closing day',
                                            help="Day of the month the payroll is closed; 31 = the last day. "
                                                 "0 = none.")
    nc_payroll_first_month = fields.Date(string='First payroll month',
                                         help="Payslips of earlier months are reported on the dashboard.")
    nc_contract_notice_days = fields.Integer(string='Contract expiry notice (days)')
    nc_papers_notice_days = fields.Integer(string='Work permit and visa expiry notice (days)')
    nc_payslip_leave_balance = fields.Boolean(string='Print the leave balance on the payslip')
    nc_payslip_send = fields.Selection(
        [('never', 'Only when someone asks'), ('confirmed', 'When confirmed'), ('paid', 'When paid')],
        string='Send payslips to employees', required=True, default='never')
    nc_payslip_send_to = fields.Selection([('work', 'Work e-mail'), ('private', 'Private e-mail')],
                                          string='Send to', required=True, default='work')
    nc_merged_entry = fields.Boolean('One entry per batch, without names')
    nc_part_month = fields.Selection(
        [('calendar', 'By the calendar days of the month'), ('working', 'By the working days of the month'),
         ('thirty', 'One thirtieth for each day worked'), ('full', 'Always pay the whole month')],
        string='Part of a month', required=True, default='calendar')
    nc_late_leave = fields.Boolean(string='Settle late leave on the next payslip')
    nc_late_leave_user_id = fields.Many2one('res.users', string='Person to tell about late leave',
                                            domain="[('company_ids', 'in', company_id), ('share', '=', False)]")
    nc_annual_leave_type_id = fields.Many2one(
        'hr.leave.type', string='Annual leave type',
        domain="[('requires_allocation', '=', True), "
               "('unpaid', '=', False), ('company_id', 'in', (False, company_id))]",
        help="The days left of this type are paid on the last payslip. Empty = they are not paid by the payroll.")
    nc_annual_leave_days = fields.Float(string='Annual leave (days per year)')
    nc_leave_pay_basis = fields.Selection(
        [('basic', 'Basic salary'), ('full', 'Basic salary and allowances')], string='A leave day is paid on',
        required=True, default='basic')
    nc_leave_month_days = fields.Float(
        string='Leave days in a month',
        help="Divisor for the value of one day of leave: 30 when leave is counted in calendar days, the number of "
             "working days of a month (for example 22 or 26) when it is counted in working days.")
    nc_provision_eos = fields.Boolean(string='Set aside end of service every month')
    nc_provision_leave = fields.Boolean(string='Set aside annual leave every month')
    eos_expense_id = fields.Many2one('account.account', string='End of service expense',
                                     domain="[('company_ids', 'in', company_id)]")
    eos_liability_id = fields.Many2one('account.account', string='End of service provision (liability)',
                                       domain="[('company_ids', 'in', company_id)]")
    leave_expense_id = fields.Many2one('account.account', string='Leave expense',
                                       domain="[('company_ids', 'in', company_id)]")
    leave_liability_id = fields.Many2one('account.account', string='Leave provision (liability)',
                                         domain="[('company_ids', 'in', company_id)]")

    insurance_expense_id = fields.Many2one('account.account', string="Employer's share of the insurance (expense)",
                                           domain="[('company_ids', 'in', company_id)]")
    insurance_liability_id = fields.Many2one('account.account', string='Owed to the insurance authority (liability)',
                                             domain="[('company_ids', 'in', company_id)]")

    @api.model
    def _nc_insurance_rules(self):
        """(rules of the employee's share, rules of the employer's share). A localization adds its own."""
        return (self.env.ref('ncollection_payroll.rule_insurance_employee'),
                self.env.ref('ncollection_payroll.rule_insurance_employer'))

    def _nc_save_insurance_accounts(self):
        """The employee's share is held back from the salary and owed to the authority; the employer's is a cost."""
        expense, liability = self.insurance_expense_id, self.insurance_liability_id
        if bool(expense) != bool(liability):
            raise ValidationError(self.env._("Choose both accounts of the social insurance, or none."))
        if not expense:
            return
        self._nc_check_accounts(expense, liability)
        employee, employer = (rules.sudo().with_company(self.company_id) for rules in self._nc_insurance_rules())
        employee.write({'account_debit': liability.id, 'account_credit': False})
        employer.write({'account_debit': expense.id, 'account_credit': liability.id})

    def _nc_check_accounts(self, expense, liability):
        if expense == liability:
            raise ValidationError(self.env._("The expense and the liability account cannot be the same."))
        if (expense | liability).sudo().filtered(lambda a: self.company_id not in a.company_ids):
            raise ValidationError(self.env._("The accounts belong to another company."))

    @api.model
    def _nc_provision_rules(self):
        """kind -> (rule that books the provision, rules that pay the benefit). A localization adds its own."""
        ref = self.env.ref
        return {'eos': (ref('ncollection_payroll.rule_eos_provision'), ref('ncollection_payroll.rule_eos')),
                'leave': (ref('ncollection_payroll.rule_leave_provision'), ref('ncollection_payroll.rule_leave_pay'))}

    def _nc_save_provision_accounts(self):
        """Provision: expense to liability. While it is on, the benefit is paid out of the liability, otherwise out
        of the expense account: the same money is never expensed twice."""
        for kind, (provision, payout) in self._nc_provision_rules().items():
            expense, liability = self[kind + '_expense_id'], self[kind + '_liability_id']
            active = self['nc_provision_' + kind]
            if active and not (expense and liability):
                raise ValidationError(self.env._("Choose the expense and the liability account of the provision."))
            if expense or liability:
                self._nc_check_accounts(expense, liability)
            provision.sudo().with_company(self.company_id).write(
                {'account_debit': expense.id, 'account_credit': liability.id})
            source = liability if active else expense
            if source:
                payout.sudo().with_company(self.company_id).write({'account_debit': source.id})

    @api.model
    def _nc_setting_fields(self):
        """The res.company fields this screen may write; a localization adds its own."""
        return ['nc_payroll_second_approver', 'nc_payroll_journal_id', 'nc_payroll_month_days', 'nc_payroll_day_hours', 'nc_overtime_source',
                'nc_overtime_rate', 'nc_overtime_night_rate', 'nc_overtime_rest_rate', 'nc_night_from', 'nc_night_to',
                'nc_payroll_closing_day', 'nc_payroll_first_month', 'nc_contract_notice_days', 'nc_papers_notice_days',
                'nc_payslip_leave_balance', 'nc_annual_leave_type_id', 'nc_annual_leave_days', 'nc_leave_pay_basis',
                'nc_leave_month_days', 'nc_provision_eos', 'nc_provision_leave', 'nc_part_month', 'nc_late_leave',
                'nc_late_leave_user_id', 'nc_payslip_send', 'nc_payslip_send_to', 'nc_merged_entry']

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        company = self.env.company.sudo()
        for name in self._nc_setting_fields():
            if name in fields_list:
                value = company[name]
                values[name] = value.id if isinstance(value, models.BaseModel) else value
        for kind, (provision, _payout) in self._nc_provision_rules().items():
            rule = provision.sudo().with_company(company)
            values.update({kind + '_expense_id': rule.account_debit.id,
                           kind + '_liability_id': rule.account_credit.id})
        employer = self._nc_insurance_rules()[1].sudo().with_company(company)
        values.update(insurance_expense_id=employer.account_debit[:1].id,
                      insurance_liability_id=employer.account_credit[:1].id)
        return {name: value for name, value in values.items() if name in fields_list}

    def action_save(self):
        self.ensure_one()
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager changes the payroll settings."))
        company = self.company_id
        if company not in self.env.companies:
            raise AccessError(self.env._("These settings belong to another company."))
        journal = self.nc_payroll_journal_id.sudo()
        if journal and (journal.company_id != company or journal.type != 'general'):
            raise ValidationError(self.env._("The salary journal is a general journal of this company."))
        if self.nc_payroll_month_days <= 0 or self.nc_payroll_day_hours <= 0:
            raise ValidationError(self.env._("The days of a month and the hours of a day are more than zero."))
        leave_type = self.nc_annual_leave_type_id.sudo()
        if leave_type and (not leave_type.requires_allocation or leave_type.company_id not in (
                self.env['res.company'], company)):
            raise ValidationError(self.env._("The annual leave type is a type with allocations of this company."))
        if self.nc_provision_leave and not self.nc_annual_leave_days:
            raise ValidationError(self.env._("Enter the days of annual leave per year for the provision."))
        self._nc_save_provision_accounts()
        self._nc_save_insurance_accounts()
        values = {name: self._fields[name].convert_to_write(self[name], self) for name in self._nc_setting_fields()}
        changed = {name: value for name, value in values.items()
                   if company.sudo()._fields[name].convert_to_write(company.sudo()[name], company) != value}
        if changed:
            company.sudo().write(changed)
        return {'type': 'ir.actions.act_window_close'}
