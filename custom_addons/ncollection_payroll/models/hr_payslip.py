# -*- coding: utf-8 -*-
"""What NCollection adds to the OCA payslip: inputs filled from real records, dated parameters, salary journal.

Input codes the standard structure reads (``inputs.<CODE>.amount``):
  LOAN / ADVANCE   unpaid installments of approved loans / advances due in the period (marked paid on confirmation)
  OVERTIME_HOURS   validated overtime hours of the employee's attendances in the period
  UNPAID_DAYS      days of validated time off of an UNPAID leave type inside the period
They are refreshed on every Compute, so a figure on a payslip is always the one in the records.
"""
from datetime import datetime, time

from odoo import api, fields, models
from odoo.exceptions import UserError

NC_INPUTS = {
    'LOAN': 'Loan installment', 'ADVANCE': 'Salary advance repayment',
    'OVERTIME_HOURS': 'Validated overtime hours', 'UNPAID_DAYS': 'Unpaid leave days',
}


class _Params:
    """``payroll.param('CODE')`` inside a salary rule: the value in force at the payslip's end date."""

    def __init__(self, slip, country):
        self._slip, self._country, self.used = slip, country, slip.env['ncollection.payroll.parameter']

    def __call__(self, code, country=None):
        param = self._slip.env['ncollection.payroll.parameter']._nc_get(
            country or self._country, code, self._slip.date_to)
        self.used |= param
        return param.value


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_parameter_ids = fields.Many2many('ncollection.payroll.parameter', string='Parameters used', readonly=True,
                                        copy=False)
    nc_unverified_parameters = fields.Boolean(compute='_compute_nc_unverified', string='Unverified parameters')
    nc_loan_line_ids = fields.One2many('ncollection.payroll.loan.line', 'payslip_id', string='Loan installments',
                                       readonly=True)

    @api.depends('nc_parameter_ids.verified')
    def _compute_nc_unverified(self):
        for slip in self:
            slip.nc_unverified_parameters = bool(slip.nc_parameter_ids.filtered(lambda p: not p.verified))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('journal_id'):
                company = self.env['res.company'].browse(vals.get('company_id')) if vals.get('company_id') \
                    else self.env.company
                if company.nc_payroll_journal_id:
                    vals['journal_id'] = company.nc_payroll_journal_id.id
        return super().create(vals_list)

    # ------------------------------------------------------------------ parameters for the rules
    def get_payroll_dict(self, contracts):
        res = super().get_payroll_dict(contracts)
        country = (self.company_id.country_id.code or '').upper()
        params = _Params(self, country)
        self.env.cr.cache.setdefault('nc_payroll_params', {})[self.id] = params
        res['param'] = params
        res['month_days'] = self.company_id.nc_payroll_month_days or 30.0
        res['day_hours'] = self.company_id.nc_payroll_day_hours or 8.0
        res['overtime_rate'] = self.company_id.nc_overtime_rate or 1.0
        return res

    def compute_sheet(self):
        for slip in self:
            if slip.state not in ('draft', 'verify'):
                raise UserError(self.env._("Only a draft payslip can be computed."))
            slip._nc_refresh_inputs()
        result = super().compute_sheet()
        for slip in self:
            params = self.env.cr.cache.get('nc_payroll_params', {}).pop(slip.id, None)
            slip.nc_parameter_ids = [(6, 0, params.used.ids if params else [])]
        return result

    # ------------------------------------------------------------------ inputs from real records
    def _nc_period(self):
        return (datetime.combine(self.date_from, time.min), datetime.combine(self.date_to, time.max))

    def _nc_due_loan_lines(self):
        return self.env['ncollection.payroll.loan.line'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('loan_id.state', '=', 'approved'), ('paid', '=', False),
            ('date', '<=', self.date_to), '|', ('payslip_id', '=', False), ('payslip_id', '=', self.id)])

    def _nc_input_amounts(self):
        self.ensure_one()
        lines = self._nc_due_loan_lines()
        start, end = self._nc_period()
        attendances = self.env['hr.attendance'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('check_in', '>=', start), ('check_in', '<=', end)])
        unpaid = 0.0
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', '=', self.employee_id.id), ('state', '=', 'validate'),
                ('holiday_status_id.unpaid', '=', True),
                ('request_date_from', '<=', self.date_to), ('request_date_to', '>=', self.date_from)]):
            first, last = max(leave.request_date_from, self.date_from), min(leave.request_date_to, self.date_to)
            total = (leave.request_date_to - leave.request_date_from).days + 1
            # the leave's own day count, pro rata to the part inside this period (weekends follow the leave's count)
            unpaid += leave.number_of_days * ((last - first).days + 1) / total if total else 0.0
        return {
            'LOAN': sum(lines.filtered(lambda ln: ln.kind == 'loan').mapped('amount')),
            'ADVANCE': sum(lines.filtered(lambda ln: ln.kind == 'advance').mapped('amount')),
            'OVERTIME_HOURS': sum(attendances.mapped('validated_overtime_hours')),
            'UNPAID_DAYS': round(unpaid, 2),
        }, lines

    def _nc_refresh_inputs(self):
        self.ensure_one()
        if not self.contract_id:
            return
        amounts, lines = self._nc_input_amounts()
        Input = self.env['hr.payslip.input']
        for code, amount in amounts.items():
            line = self.input_line_ids.filtered(lambda i, c=code: i.code == c)
            if line:
                line.amount = amount
            elif amount:
                Input.create({'payslip_id': self.id, 'code': code, 'name': self.env._(NC_INPUTS[code]),
                              'amount': amount, 'contract_id': self.contract_id.id})
        # reserve the installments for this payslip (released if it is cancelled)
        self.env['ncollection.payroll.loan.line'].sudo().search(
            [('payslip_id', '=', self.id), ('paid', '=', False)]).write({'payslip_id': False})
        lines.write({'payslip_id': self.id})

    # ------------------------------------------------------------------ confirmation / cancellation
    def action_payslip_done(self):
        run = self.mapped('payslip_run_id').filtered(lambda r: r.nc_approval_state != 'approved')
        if run:
            raise UserError(self.env._("The batch %s is not approved yet.", ', '.join(run.mapped('name'))))
        if not self.env.context.get('nc_batch_approved') and self.filtered(
                lambda s: not s.payslip_run_id and s.nc_unverified_parameters):
            raise UserError(self.env._(
                "This payslip uses payroll parameters nobody has verified against the official text yet."))
        for slip in self:   # OCA action_payslip_done is not multi-record safe (reads a field of self)
            super(HrPayslip, slip).action_payslip_done()
        result = True
        lines = self.env['ncollection.payroll.loan.line'].sudo().search([('payslip_id', 'in', self.ids)])
        lines.write({'paid': True})
        for loan in lines.loan_id.filtered(lambda ln: ln.balance <= 0.0001):
            loan.state = 'repaid'
        return result

    def action_payslip_cancel(self):
        result = super().action_payslip_cancel()
        lines = self.env['ncollection.payroll.loan.line'].sudo().search([('payslip_id', 'in', self.ids)])
        lines.loan_id.filtered(lambda ln: ln.state == 'repaid').write({'state': 'approved'})
        lines.write({'paid': False, 'payslip_id': False})
        return result
