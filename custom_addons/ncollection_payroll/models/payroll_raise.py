# -*- coding: utf-8 -*-
"""A salary increase for several employees at once: each gets a new version of their contract from the chosen day.
The history stays, and payslips already confirmed are not touched."""
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .payroll_payment import check_manager

ALLOWANCES = ('nc_housing_allowance', 'nc_transport_allowance', 'nc_other_allowance')


class PayrollRaise(models.TransientModel):
    _name = 'ncollection.payroll.raise'
    _description = 'Salary Increase'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date('Starts on', required=True, default=lambda self: fields.Date.context_today(self).replace(
        day=1) + relativedelta(months=1))
    method = fields.Selection([('percent', 'Percentage'), ('amount', 'Fixed amount')], required=True,
                              default='percent')
    percent = fields.Float('Increase (%)')
    amount = fields.Monetary('Increase')
    with_allowances = fields.Boolean('Also on the allowances')
    employee_ids = fields.Many2many('hr.employee', string='Employees', domain="[('company_id', '=', company_id)]")
    line_ids = fields.One2many('ncollection.payroll.raise.line', 'raise_id', string='New salaries')

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if self.env.context.get('active_model') == 'hr.employee' and self.env.context.get('active_ids'):
            chosen = self.env['hr.employee'].browse(self.env.context['active_ids']).exists()
            values['employee_ids'] = [(6, 0, chosen.filtered(lambda e: e.company_id == self.env.company).ids)]
        return values

    @api.onchange('employee_ids', 'date', 'method', 'percent', 'amount')
    def _onchange_lines(self):
        self.line_ids = [(5, 0, 0)] + [
            (0, 0, {'employee_id': employee._origin.id, **self._nc_line_values(employee._origin)})
            for employee in self.employee_ids if self.date]

    def _nc_line_values(self, employee):
        version = employee.sudo()._get_version(self.date)
        wage = version.wage
        new = wage * (1 + self.percent / 100.0) if self.method == 'percent' else wage + self.amount
        later = employee.sudo().version_ids.filtered(lambda v: v.active and v.date_version > self.date)
        return {'wage': wage, 'new_wage': self.company_id.currency_id.round(new),
                'note': self.env._('A later change is already planned and keeps its own salary.') if later else False}

    def action_apply(self):
        self.ensure_one()
        check_manager(self.env, self.env._('Only a payroll manager changes salaries.'))
        if self.company_id not in self.env.companies:
            raise AccessError(self.env._('These employees belong to another company.'))
        lines = self.line_ids.filtered('employee_id')
        if not lines:
            raise UserError(self.env._('Choose the employees first.'))
        if lines.employee_id.filtered(lambda e: e.company_id != self.company_id):
            raise UserError(self.env._('These employees belong to another company.'))
        if len(lines.employee_id) != len(lines):
            raise UserError(self.env._('An employee is in the list twice.'))
        wrong = lines.filtered(lambda ln: ln.new_wage <= 0)
        if wrong:
            raise UserError(self.env._('The new salary must be more than zero: %s', ', '.join(
                wrong.employee_id.mapped('name'))))
        outside = lines.employee_id.filtered(lambda e: not self.env['hr.payslip']._nc_in_contract(
            e.sudo()._get_version(self.date), self.date))
        if outside:
            raise UserError(self.env._('No running contract on %(date)s: %(names)s', date=self.date, names=', '.join(
                outside.mapped('name'))))
        for line in lines:
            line._nc_apply()
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'message': self.env._('%s salaries changed.', len(lines)),
            'next': {'type': 'ir.actions.act_window_close'}}}


class PayrollRaiseLine(models.TransientModel):
    _name = 'ncollection.payroll.raise.line'
    _description = 'Salary Increase of an Employee'

    raise_id = fields.Many2one('ncollection.payroll.raise', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='raise_id.currency_id')
    employee_id = fields.Many2one('hr.employee', required=True, readonly=True)
    wage = fields.Monetary('Basic salary now', readonly=True)
    new_wage = fields.Monetary('New basic salary')
    difference = fields.Monetary(compute='_compute_difference')
    note = fields.Char(readonly=True)

    @api.depends('wage', 'new_wage')
    def _compute_difference(self):
        for line in self:
            line.difference = line.new_wage - line.wage

    def _nc_apply(self):
        self.ensure_one()
        wizard, employee = self.raise_id, self.employee_id
        before = employee.sudo()._get_version(wizard.date)
        values, currency = {'wage': self.new_wage}, wizard.currency_id
        if wizard.with_allowances and before.wage:
            # the allowances follow the basic salary the manager sees on this line
            values.update({name: currency.round(before[name] * self.new_wage / before.wage) for name in ALLOWANCES})
        version = employee.create_version({'date_version': wizard.date})
        version.write(values)
        # payslips in preparation for that time carry the new contract; the confirmed or submitted ones stay
        open_slips = self.env['hr.payslip'].search([
            ('employee_id', '=', employee.id), ('company_id', '=', wizard.company_id.id),
            ('state', 'in', ('draft', 'verify')), ('date_from', '>=', wizard.date), ('contract_id', '=', before.id)])
        (open_slips - open_slips._nc_frozen()).contract_id = version
