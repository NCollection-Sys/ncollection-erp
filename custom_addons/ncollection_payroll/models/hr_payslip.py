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
from odoo.exceptions import AccessError, UserError

NC_INPUTS = {
    'LOAN': 'Loan installment', 'ADVANCE': 'Salary advance repayment',
    'OVERTIME_HOURS': 'Validated overtime hours', 'UNPAID_DAYS': 'Unpaid leave days',
}


def _nc_param_function(slip, country, used):
    """``payroll.param('CODE')`` inside a salary rule: the value in force at the payslip's end date, as a plain float.
    A closure, not an object: a rule sees no attribute to reach the payslip, its env or sudo (safe_eval blocks only
    dunder names). The parameters used are collected in ``used`` (a list held outside the rule context)."""
    Param = slip.env['ncollection.payroll.parameter']

    def param(code, country_code=None):
        record = Param._nc_get(country_code or country, code, slip.date_to)
        used.append(record.id)
        return float(record.value)
    return param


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
            self._nc_check_run_open(vals.get('payslip_run_id'))
            if not vals.get('journal_id'):
                company = self.env['res.company'].browse(vals.get('company_id')) if vals.get('company_id') \
                    else self.env.company
                if company.nc_payroll_journal_id:
                    vals['journal_id'] = company.nc_payroll_journal_id.id
        return super().create(vals_list)

    def write(self, vals):
        if 'nc_parameter_ids' in vals and not self.env.su:
            raise AccessError(self.env._("The parameters used are recorded by the computation only."))
        if vals.get('payslip_run_id'):
            self._nc_check_run_open(vals['payslip_run_id'])
        return super().write(vals)

    def _nc_check_run_open(self, run_id):
        """A batch under review or approved is frozen: no payslip joins it (it would be confirmed unreviewed)."""
        run = self.env['hr.payslip.run'].browse(run_id) if run_id else self.env['hr.payslip.run']
        if run and run.nc_approval_state != 'draft':
            raise UserError(self.env._("The batch %s is submitted or approved; set it back to draft first.", run.name))

    # ------------------------------------------------------------------ parameters for the rules
    def get_payroll_dict(self, contracts):
        res = super().get_payroll_dict(contracts)
        country = (self.company_id.country_id.code or '').upper()
        used = self.env.cr.cache.setdefault('nc_payroll_params', {}).setdefault(self.id, [])
        used.clear()
        res['param'] = _nc_param_function(self, country, used)
        res['month_days'] = self.company_id.nc_payroll_month_days or 30.0
        res['day_hours'] = self.company_id.nc_payroll_day_hours or 8.0
        res['overtime_rate'] = self.company_id.nc_overtime_rate or 1.0
        return res

    def compute_sheet(self):
        for slip in self:
            if slip.state not in ('draft', 'verify'):
                raise UserError(self.env._("Only a draft payslip can be computed."))
            if slip.payslip_run_id.nc_approval_state == 'approved':
                raise UserError(self.env._("The batch %s is approved; set it back to draft to recompute.",
                                           slip.payslip_run_id.name))
            slip._nc_refresh_inputs()
        result = super().compute_sheet()
        for slip in self:
            used = self.env.cr.cache.get('nc_payroll_params', {}).pop(slip.id, [])
            slip.sudo().nc_parameter_ids = [(6, 0, sorted(set(used)))]
        return result

    # ------------------------------------------------------------------ inputs from real records
    def _nc_period(self):
        return (datetime.combine(self.date_from, time.min), datetime.combine(self.date_to, time.max))

    def _nc_due_loan_lines(self):
        # serialise two payslips of the same employee computed at once: an installment is reserved by one only
        self.env.cr.execute("SELECT id FROM ncollection_payroll_loan_line WHERE employee_id = %s AND paid IS NOT TRUE "
                            "FOR UPDATE", [self.employee_id.id])
        return self.env['ncollection.payroll.loan.line'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('company_id', '=', self.company_id.id),
            ('loan_id.state', '=', 'approved'), ('paid', '=', False),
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
        if not self.env.user.has_group('payroll.group_payroll_manager') and not self.env.su:
            raise AccessError(self.env._("Only a payroll manager confirms payslips."))
        run = self.mapped('payslip_run_id').filtered(lambda r: r.nc_approval_state != 'approved')
        if run:
            raise UserError(self.env._("The batch %s is not approved yet.", ', '.join(run.mapped('name'))))
        # a batch's slips were checked when the batch was approved; a slip outside a batch is checked here.
        # (no context switch: a client could send one over RPC)
        if self.filtered(lambda s: not s.payslip_run_id and s.nc_unverified_parameters):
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

    def _nc_salary_payable_lines(self):
        """The open net-salary lines of the posted entries: reconcilable payable lines with a partner."""
        return self.move_id.filtered(lambda m: m.state == 'posted').line_ids.filtered(
            lambda ln: ln.account_id.account_type == 'liability_payable' and ln.partner_id and ln.credit > 0)

    def action_payslip_cancel(self):
        """Never delete a posted salary entry (OCA unlinks it unless the journal is hash-locked): reverse it, and
        refuse while the salary is already paid - unreconcile the payment first, as for any paid document."""
        for slip in self.filtered(lambda s: s.move_id.state == 'posted'):
            if slip._nc_salary_payable_lines().filtered(lambda ln: ln.matched_debit_ids):
                raise UserError(self.env._(
                    'Payslip %s is already paid. Unreconcile its payment before cancelling it.',
                    slip.number or slip.name))
            reversal = slip.move_id._reverse_moves(
                [{'ref': self.env._('Reversal of %s', slip.move_id.name)}], cancel=True)
            slip.message_post(body=self.env._('Salary entry %(move)s reversed by %(rev)s.',
                                              move=slip.move_id.name, rev=reversal.name))
            slip.move_id = False   # OCA's cancel then has nothing to delete
        result = super().action_payslip_cancel()
        lines = self.env['ncollection.payroll.loan.line'].sudo().search([('payslip_id', 'in', self.ids)])
        lines.loan_id.filtered(lambda ln: ln.state == 'repaid').write({'state': 'approved'})
        lines.write({'paid': False, 'payslip_id': False})
        return result
