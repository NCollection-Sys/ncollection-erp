# -*- coding: utf-8 -*-
"""Payroll > Reporting > End of Service and Leave: for each employee, what the company owes if they left on a date,
and how much of it the books already carry. Also the preview of one leaver's final figures (employee > Actions)."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError


class PayrollBalanceWizard(models.TransientModel):
    _name = 'ncollection.payroll.balance.wizard'
    _description = 'End of service and leave balances'

    date = fields.Date('On', required=True, default=fields.Date.context_today)
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    employee_ids = fields.Many2many('hr.employee', string='Employees', help="Empty = every employee with a contract.",
                                    domain="[('company_id', '=', company_id)]",
                                    default=lambda self: self._default_employees())

    @api.model
    def _default_employees(self):
        if self.env.context.get('active_model') != 'hr.employee':
            return False
        return self.env['hr.employee'].browse(self.env.context.get('active_ids', [])).filtered(
            lambda e: e.company_id == self.env.company)

    def action_show(self):
        self.ensure_one()
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager sees these figures."))
        if self.company_id not in self.env.companies:
            raise AccessError(self.env._("These figures belong to another company."))
        # the employees are read as the user first (company and record rules), the salary figures after that
        employees = self.employee_ids or self.env['hr.employee'].search([('company_id', '=', self.company_id.id)])
        if employees.company_id - self.company_id:
            raise UserError(self.env._("Choose employees of %s.", self.company_id.name))
        values = [self._nc_line(employee) for employee in employees.sudo()
                  if employee.version_id.contract_date_start and employee.version_id.contract_date_start <= self.date]
        if not values:
            raise UserError(self.env._("No employee has a contract on this date."))
        lines = self.env['ncollection.payroll.balance'].create(values)
        action = self.env['ir.actions.act_window']._for_xml_id('ncollection_payroll.action_payroll_balance')
        action['domain'] = [('id', 'in', lines.ids)]
        if len(lines) == 1:
            action.update(views=[(False, 'form')], res_id=lines.id)
        return action

    def _nc_line(self, employee):
        Slip = self.env['hr.payslip'].sudo()
        version, date = employee.version_id, self.date
        if version.contract_date_end:
            date = min(date, version.contract_date_end)
        Param = self.env['ncollection.payroll.parameter']
        country = (self.company_id.country_id.code or '').upper()

        def param(code, country_code=None):
            return Param._nc_get(country_code or country, code, date).value
        optional = Slip._nc_optional(param, date)
        lines = self.env['hr.payslip.line'].sudo().search([
            ('employee_id', '=', employee.id), ('slip_id.state', '=', 'done'), ('slip_id.date_to', '<=', self.date),
            ('slip_id.company_id', '=', self.company_id.id)])

        def booked(plus, minus):
            total = {'plus': 0.0, 'minus': 0.0}
            for line in lines:
                if line.code in plus or line.code in minus:
                    total['plus' if line.code in plus else 'minus'] += line.total
            return max(total['plus'] - total['minus'], 0.0)
        loans = self.env['ncollection.payroll.loan'].sudo().search([
            ('employee_id', '=', employee.id), ('state', '=', 'approved'), ('company_id', '=', self.company_id.id)])
        days = Slip._nc_leave_balance(version, date)
        benefit_codes = self._nc_benefit_codes()
        return {
            'employee_id': employee.id, 'company_id': self.company_id.id, 'date': date,
            'department_id': employee.department_id.id,
            'date_start': version.contract_date_start, 'date_end': version.contract_date_end,
            'service_years': Slip._nc_service_years(version, date), 'wage': version.wage,
            'eos_due': Slip._nc_eos_amount(version, date, param, optional),
            'eos_earned': Slip._nc_eos_amount(version, date, param, optional, accrual=True),
            'eos_booked': booked(('EOS_PROVISION',), benefit_codes),
            'leave_days': days,
            'leave_due': self.company_id.currency_id.round(days * Slip._nc_leave_day_value(version)),
            'leave_booked': booked(('LEAVE_PROVISION',), ('LEAVE_PAY',)),
            'loans': sum(loans.mapped('balance')),
        }

    @api.model
    def _nc_benefit_codes(self):
        """Codes of the salary rules that pay the benefit; a localization with its own rule adds it."""
        return ('EOS',)


class PayrollBalance(models.TransientModel):
    _name = 'ncollection.payroll.balance'
    _description = 'End of service and leave of an employee'
    _order = 'employee_id'
    _rec_name = 'employee_id'

    employee_id = fields.Many2one('hr.employee', readonly=True)
    department_id = fields.Many2one('hr.department', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date('On', readonly=True)
    date_start = fields.Date('Contract start', readonly=True)
    date_end = fields.Date('Contract end', readonly=True)
    wage = fields.Monetary('Basic salary', readonly=True)
    service_years = fields.Float('Years of service', digits=(16, 2), readonly=True)
    eos_due = fields.Monetary('End of service if leaving', readonly=True)
    eos_earned = fields.Monetary('End of service earned', readonly=True,
                                 help="What the books should carry: also before the minimum service is reached.")
    eos_booked = fields.Monetary('End of service booked', readonly=True,
                                 help="Provisions of the confirmed payslips, less what was paid.")
    leave_days = fields.Float('Leave days left', digits=(16, 2), readonly=True)
    leave_due = fields.Monetary('Value of the leave', readonly=True)
    leave_booked = fields.Monetary('Leave booked', readonly=True)
    loans = fields.Monetary('Loans still owed', readonly=True)
    total_due = fields.Monetary('Total if leaving', compute='_compute_total', help="Before the last salary.")

    @api.depends('eos_due', 'leave_due', 'loans')
    def _compute_total(self):
        for line in self:
            line.total_due = line.eos_due + line.leave_due - line.loans
