# -*- coding: utf-8 -*-
"""Recurring bonuses and deductions of an employee: one month, until a total is reached, or without an end.

Every payslip computation takes what is due (input BONUS or DEDUCTION) and RESERVES it on a line linked to the payslip,
exactly as loan installments do: confirming the payslip makes it applied, cancelling it gives it back. So a bonus is
paid once per period and a deduction never exceeds its total, whatever is recomputed or cancelled. The figures are
approved with the batch (four eyes), like every other figure of the payslip."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class PayrollAdjustment(models.Model):
    _name = 'ncollection.payroll.adjustment'
    _description = 'Recurring bonus or deduction'
    _inherit = ['mail.thread']
    _order = 'state, date_start desc, id desc'

    name = fields.Char('Description', required=True, tracking=True)
    employee_id = fields.Many2one('hr.employee', required=True, index=True, tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    kind = fields.Selection([('bonus', 'Bonus'), ('deduction', 'Deduction')], required=True, default='bonus',
                            tracking=True)
    amount = fields.Monetary('Amount per payslip', required=True, tracking=True)
    duration = fields.Selection([('once', 'One time'), ('limited', 'Until a total is reached'),
                                 ('unlimited', 'Every month, no end')], required=True, default='once', tracking=True)
    total_amount = fields.Monetary('Total to reach', tracking=True)
    date_start = fields.Date('Starts on', required=True, default=lambda self: fields.Date.today().replace(day=1),
                             tracking=True, help='Applied from the first payslip whose period ends on or after this '
                                                 'date.')
    date_end = fields.Date('Ends on', tracking=True, help='Optional. Not applied to a period that starts after it.')
    note = fields.Text()
    state = fields.Selection([('running', 'Running'), ('done', 'Completed'), ('cancelled', 'Cancelled')],
                             default='running', required=True, readonly=True, copy=False, tracking=True)
    line_ids = fields.One2many('ncollection.payroll.adjustment.line', 'adjustment_id', readonly=True, copy=False)
    applied_amount = fields.Monetary('Applied so far', compute='_compute_applied', store=True)
    remaining_amount = fields.Monetary('Remaining', compute='_compute_applied', store=True)

    _NC_PROTECTED = ('state', 'applied_amount', 'remaining_amount', 'line_ids')

    @api.depends('line_ids.applied', 'line_ids.amount', 'total_amount', 'amount', 'duration')
    def _compute_applied(self):
        for adj in self:
            adj.applied_amount = sum(adj.line_ids.filtered('applied').mapped('amount'))
            target = {'limited': adj.total_amount, 'once': adj.amount}.get(adj.duration, 0.0)
            adj.remaining_amount = max(target - adj.applied_amount, 0.0)

    @api.constrains('amount', 'total_amount', 'duration', 'date_start', 'date_end')
    def _check_amounts(self):
        for adj in self:
            if adj.amount <= 0:
                raise ValidationError(self.env._('The amount must be positive; choose Deduction to take it off the '
                                                 'salary.'))
            if adj.duration == 'limited' and adj.total_amount < adj.amount:
                raise ValidationError(self.env._('The total to reach cannot be less than the amount per payslip.'))
            if adj.date_end and adj.date_end < adj.date_start:
                raise ValidationError(self.env._('The end date is before the start date.'))

    @api.constrains('employee_id', 'company_id')
    def _check_company(self):
        for adj in self:
            if adj.employee_id.company_id and adj.employee_id.company_id != adj.company_id:
                raise ValidationError(self.env._('The employee belongs to another company.'))

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_refuse_protected(vals_list)
        return super().create(vals_list)

    def write(self, vals):
        self._nc_refuse_protected([vals])
        if {'employee_id', 'kind', 'company_id', 'duration'} & set(vals) and self.sudo().line_ids:
            raise UserError(self.env._('This record was already used by a payslip: complete it and create a new one.'))
        if {'amount', 'total_amount', 'date_start', 'date_end'} & set(vals) \
                and self.filtered(lambda a: a.state != 'running'):
            raise UserError(self.env._('Only a running record can be changed.'))
        return super().write(vals)

    def _nc_refuse_protected(self, vals_list):
        if not self.env.su and any(set(self._NC_PROTECTED) & set(vals) for vals in vals_list):
            raise AccessError(self.env._('The status is set by the Complete, Cancel and Reopen actions only.'))

    @api.ondelete(at_uninstall=False)
    def _unlink_unused_only(self):
        if self.sudo().line_ids:
            raise UserError(self.env._('A bonus or deduction used by a payslip is kept: complete it instead.'))

    def action_complete(self):
        self.check_access('write')
        self.filtered(lambda a: a.state == 'running').sudo().state = 'done'

    def action_cancel(self):
        self.check_access('write')
        if self.sudo().line_ids.filtered('applied'):
            raise UserError(self.env._('Part of it is already on a confirmed payslip: complete it instead.'))
        self.filtered(lambda a: a.state == 'running').sudo().state = 'cancelled'

    def action_reopen(self):
        self.check_access('write')
        for adj in self.filtered(lambda a: a.state != 'running'):
            if adj.duration != 'unlimited' and adj.currency_id.is_zero(adj.remaining_amount):
                raise UserError(self.env._('Nothing remains to apply on %s.', adj.name))
            adj.sudo().state = 'running'

    def _nc_due_amount(self, slip):
        """What this record puts on ``slip`` (0 = nothing): once per period, never beyond the total."""
        self.ensure_one()
        others = self.line_ids.filtered(lambda ln: ln.payslip_id != slip)
        if self.date_start > slip.date_to or (self.date_end and self.date_end < slip.date_from):
            return 0.0
        if others.filtered(lambda ln: ln.payslip_id.date_from <= slip.date_to
                           and ln.payslip_id.date_to >= slip.date_from):
            return 0.0
        if self.duration == 'unlimited':
            return self.amount
        if self.duration == 'once':
            return 0.0 if others else self.amount
        return max(min(self.amount, self.total_amount - sum(others.mapped('amount'))), 0.0)


class PayrollAdjustmentLine(models.Model):
    _name = 'ncollection.payroll.adjustment.line'
    _description = 'Bonus or deduction on a payslip'
    _order = 'id'

    adjustment_id = fields.Many2one('ncollection.payroll.adjustment', required=True, ondelete='cascade', index=True)
    name = fields.Char(related='adjustment_id.name')
    kind = fields.Selection(related='adjustment_id.kind', store=True)
    employee_id = fields.Many2one(related='adjustment_id.employee_id', store=True, index=True)
    company_id = fields.Many2one(related='adjustment_id.company_id', store=True)
    currency_id = fields.Many2one(related='adjustment_id.currency_id')
    payslip_id = fields.Many2one('hr.payslip', required=True, ondelete='cascade', index=True)
    amount = fields.Monetary(required=True)
    applied = fields.Boolean('Confirmed')


class PayrollAdjustmentMulti(models.TransientModel):
    _name = 'ncollection.payroll.adjustment.multi'
    _description = 'Bonus or deduction for several employees'

    name = fields.Char('Description', required=True)
    employee_ids = fields.Many2many('hr.employee', string='Employees', required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    kind = fields.Selection([('bonus', 'Bonus'), ('deduction', 'Deduction')], required=True, default='bonus')
    amount = fields.Monetary('Amount per payslip', required=True)
    duration = fields.Selection([('once', 'One time'), ('limited', 'Until a total is reached'),
                                 ('unlimited', 'Every month, no end')], required=True, default='once')
    total_amount = fields.Monetary('Total to reach (each employee)')
    date_start = fields.Date('Starts on', required=True, default=lambda self: fields.Date.today().replace(day=1))
    date_end = fields.Date('Ends on')

    def action_create_records(self):
        """One record per employee, created as the user: the same record rules as creating them one by one."""
        self.ensure_one()
        records = self.env['ncollection.payroll.adjustment'].create([{
            'name': self.name, 'employee_id': employee.id, 'company_id': self.company_id.id, 'kind': self.kind,
            'amount': self.amount, 'duration': self.duration, 'total_amount': self.total_amount,
            'date_start': self.date_start, 'date_end': self.date_end} for employee in self.employee_ids])
        action = self.env['ir.actions.act_window']._for_xml_id('ncollection_payroll.action_payroll_adjustment')
        action['domain'] = [('id', 'in', records.ids)]
        return action
