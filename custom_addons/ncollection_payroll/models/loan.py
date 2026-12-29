# -*- coding: utf-8 -*-
"""Employee loans and salary advances, repaid through payslips.

A salary ADVANCE is a loan of one installment. Lifecycle: draft -> submitted -> approved (a payroll MANAGER, never the
person who submitted it) -> repaid; cancelled from draft / submitted only. The installments are planned on approval;
a payslip of the month takes every unpaid installment due in its period as the LOAN / ADVANCE input, marks it paid when
the payslip is confirmed, and releases it again if that payslip is cancelled. Nothing is ever deducted twice: an
installment is linked to at most one confirmed payslip.
"""
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class PayrollLoan(models.Model):
    _name = 'ncollection.payroll.loan'
    _description = 'Employee loan or salary advance'
    _inherit = ['mail.thread']
    _order = 'date_start desc, id desc'
    _check_company_auto = True

    name = fields.Char(readonly=True, copy=False, default='/')
    kind = fields.Selection([('loan', 'Loan'), ('advance', 'Salary advance')], required=True, default='loan',
                            tracking=True)
    employee_id = fields.Many2one('hr.employee', required=True, tracking=True, index=True, check_company=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    amount = fields.Monetary(required=True, tracking=True)
    installment_count = fields.Integer(default=1, required=True, tracking=True)
    date_start = fields.Date('First deduction month', required=True, default=fields.Date.context_today)
    reason = fields.Text()
    state = fields.Selection([('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'),
                              ('repaid', 'Repaid'), ('cancelled', 'Cancelled')],
                             default='draft', required=True, readonly=True, tracking=True, copy=False)
    submitted_by = fields.Many2one('res.users', readonly=True, copy=False)
    approved_by = fields.Many2one('res.users', readonly=True, copy=False)
    line_ids = fields.One2many('ncollection.payroll.loan.line', 'loan_id', readonly=True)
    balance = fields.Monetary(compute='_compute_balance', store=True)

    @api.depends('amount', 'line_ids.paid', 'line_ids.amount')
    def _compute_balance(self):
        for loan in self:
            loan.balance = loan.amount - sum(loan.line_ids.filtered('paid').mapped('amount'))

    @api.constrains('amount', 'installment_count', 'kind')
    def _check_amounts(self):
        for loan in self:
            if loan.amount <= 0 or loan.installment_count < 1:
                raise ValidationError(self.env._("The amount and the number of installments must be positive."))
            if loan.kind == 'advance' and loan.installment_count != 1:
                raise ValidationError(self.env._("A salary advance is repaid in one installment."))

    nc_second_approver = fields.Boolean(related='company_id.nc_payroll_second_approver')

    _NC_PROTECTED = ('state', 'submitted_by', 'approved_by', 'name')

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_refuse_protected(vals_list)
        return super().create(vals_list)

    def _nc_refuse_protected(self, vals_list):
        """State and approval trail are set by the actions only (readonly is a view hint, not a control)."""
        if not self.env.su and any(set(self._NC_PROTECTED) & set(vals) for vals in vals_list):
            raise AccessError(self.env._(
                "The status of a loan is set by its Submit, Approve and Cancel actions only."))

    def write(self, vals):
        self._nc_refuse_protected([vals])
        if {'amount', 'installment_count', 'employee_id', 'date_start', 'kind', 'company_id'} & set(vals) \
                and self.filtered(lambda ln: ln.state != 'draft'):
            raise UserError(self.env._("Only a draft loan can be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if self.filtered(lambda ln: ln.state not in ('draft', 'cancelled')):
            raise UserError(self.env._("Only a draft or cancelled loan can be deleted."))

    def action_submit(self):
        for loan in self.filtered(lambda ln: ln.state == 'draft'):
            loan.sudo().write({'state': 'submitted', 'submitted_by': self.env.uid,
                               'name': self.env['ir.sequence'].next_by_code('ncollection.payroll.loan') or '/'})

    def action_approve(self):
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager approves loans and advances."))
        for loan in self:
            second = loan.sudo().nc_second_approver
            if loan.state == 'draft' and not second:
                loan.action_submit()
            if loan.state != 'submitted':
                raise UserError(self.env._("Submit the loan before approving it."))
            if second and loan.submitted_by == self.env.user and not self.env.su:
                raise AccessError(self.env._("The person who submitted a loan cannot approve it."))
            loan._nc_plan_installments()
            loan.sudo().write({'state': 'approved', 'approved_by': self.env.uid})

    def action_cancel(self):
        for loan in self:
            if loan.state not in ('draft', 'submitted'):
                raise UserError(self.env._("An approved loan cannot be cancelled; its installments are payroll."))
            loan.sudo().state = 'cancelled'

    def _nc_plan_installments(self):
        self.ensure_one()
        # installments are written only here, after the checks of action_approve (no user ACL)
        Lines = self.env['ncollection.payroll.loan.line'].sudo()
        if self.line_ids:
            raise UserError(self.env._("This loan already has installments."))
        currency = self.currency_id
        base = currency.round(self.amount / self.installment_count)
        start = self.date_start.replace(day=1)
        vals = []
        for i in range(self.installment_count):
            amount = base if i < self.installment_count - 1 else currency.round(self.amount - base * i)
            vals.append({'loan_id': self.id, 'date': start + relativedelta(months=i), 'amount': amount})
        Lines.create(vals)


class PayrollLoanLine(models.Model):
    _name = 'ncollection.payroll.loan.line'
    _description = 'Loan installment'
    _order = 'date, id'

    loan_id = fields.Many2one('ncollection.payroll.loan', required=True, ondelete='cascade', index=True)
    employee_id = fields.Many2one(related='loan_id.employee_id', store=True, index=True)
    company_id = fields.Many2one(related='loan_id.company_id', store=True)
    kind = fields.Selection(related='loan_id.kind', store=True)
    currency_id = fields.Many2one(related='loan_id.currency_id')
    date = fields.Date(required=True)
    amount = fields.Monetary(required=True)
    payslip_id = fields.Many2one('hr.payslip', readonly=True, copy=False, index=True, ondelete='set null')
    paid = fields.Boolean(readonly=True, copy=False)
