# -*- coding: utf-8 -*-
"""The controls of the payroll: what is checked before salaries are paid.

Built-in controls are written in code and listed here so a payroll manager can change how serious they are or turn one
off. A manager may add their own: a document and a filter. A control warns; it never changes a figure and never hides
a record rule - an officer sees the warnings of their own employees only."""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools.safe_eval import datetime as safe_datetime
from odoo.tools.safe_eval import safe_eval

LEVELS = [('danger', 'Must be corrected'), ('warning', 'To check'), ('info', 'For information')]
# checks whose cure is on the employee: the others (dates, batch, computation) are cured on the payslip itself
ON_EMPLOYEE = {'contract_period', 'archived', 'no_bank', 'untrusted', 'no_email'}
RANK = {'danger': 0, 'warning': 1, 'info': 2}
TARGETS = [('hr.employee', 'Employees'), ('hr.payslip', 'Payslips in preparation'), ('hr.payslip.run', 'Batches'),
           ('hr.leave', 'Time off'), ('ncollection.payroll.loan', 'Loans and advances'),
           ('ncollection.payroll.adjustment', 'Bonuses and deductions')]


class PayrollWarning(models.Model):
    _name = 'ncollection.payroll.warning'
    _description = 'Payroll Control'
    _order = 'sequence, id'

    name = fields.Char('Control', required=True, translate=True)
    description = fields.Text(translate=True)
    sequence = fields.Integer(default=100)
    active = fields.Boolean(default=True)
    level = fields.Selection(LEVELS, required=True, default='warning')
    key = fields.Char(readonly=True, copy=False, index=True, help="Set on the controls that come with the system.")
    target = fields.Selection(TARGETS, string='Checks')
    domain = fields.Char('Filter', default='[]', help="The records this filter finds are shown as a warning.")

    _key_uniq = models.UniqueIndex('(key) WHERE key IS NOT NULL', 'This control already exists.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get('key') for vals in vals_list):
            raise AccessError(self.env._('A built-in control cannot be created by hand.'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and ('key' in vals or ({'target', 'domain'} & set(vals) and self.filtered('key'))):
            raise UserError(self.env._('What a built-in control checks cannot be changed. Change its level, turn it '
                                       'off, or add a control of your own.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_built_in(self):
        if self.filtered('key'):
            raise UserError(self.env._('A built-in control cannot be deleted: turn it off instead.'))

    @api.constrains('key', 'target', 'domain')
    def _check_filter(self):
        for control in self.filtered(lambda c: not c.key):
            if not control.target:
                raise ValidationError(self.env._('Choose what the control "%s" checks.', control.name))
            try:
                control._nc_domain().validate(self.env[control.target])
            except Exception as error:
                raise ValidationError(self.env._('The filter of the control "%(name)s" is not valid: %(error)s',
                                                 name=control.name, error=error)) from error

    def _nc_domain(self):
        self.ensure_one()
        return Domain(safe_eval(self.domain or '[]', {
            'uid': self.env.uid, 'datetime': safe_datetime, 'context_today': safe_datetime.datetime.now}))

    def _nc_find(self, extra=()):
        """The records of a manager's own control, as the current user (rules and field rights apply)."""
        self.ensure_one()
        Model = self.env[self.target]
        domain = self._nc_domain() & Domain(list(extra))
        if self.target == 'hr.leave':
            domain &= Domain('employee_id.company_id', '=', self.env.company.id)
        else:
            domain &= Domain('company_id', '=', self.env.company.id)
        if self.target == 'hr.payslip':
            domain &= Domain('state', 'in', ('draft', 'verify'))
        return Model.search(domain)

    @api.model
    def _nc_controls(self):
        """{key: control} of the built-in controls that are on."""
        return {control.key: control for control in self.sudo().search([('key', '!=', False)])}

    @api.model
    def _nc_own_controls(self, target=None):
        return self.search([('key', '=', False)] + ([('target', '=', target)] if target else []))


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_computed_on = fields.Datetime('Computed on', readonly=True, copy=False)
    nc_warning_danger = fields.Text(compute='_compute_nc_warnings', string='Must be corrected')
    nc_warning_check = fields.Text(compute='_compute_nc_warnings', string='To check')
    nc_warning_count = fields.Integer(compute='_compute_nc_warnings', string='Warnings')
    nc_fix_employee = fields.Boolean(compute='_compute_nc_warnings')
    nc_fix_parameters = fields.Boolean(compute='_compute_nc_warnings')

    @api.depends('state', 'line_ids.total', 'date_from', 'date_to', 'employee_id', 'contract_id', 'payslip_run_id')
    def _compute_nc_warnings(self):
        stored = self.filtered(lambda s: isinstance(s.id, int))
        found, controls = stored._nc_slip_checks(), {}
        for slip in self:
            texts, shown = {'danger': [], 'warning': []}, set()
            for control, hint in found.get(slip.id, []):
                values = controls.setdefault(control.id, (control.level, control.name))
                if values[0] in texts:
                    shown.add(control.key)
                    texts[values[0]].append('%s %s' % (values[1], hint) if hint else values[1])
            slip.nc_warning_danger = '\n'.join(texts['danger'])
            slip.nc_warning_check = '\n'.join(texts['warning'])
            slip.nc_warning_count = len(texts['danger']) + len(texts['warning'])
            slip.nc_fix_employee = bool(shown & ON_EMPLOYEE)
            slip.nc_fix_parameters = 'unverified' in shown

    def _nc_slip_checks(self):
        """{payslip id: [(control, detail)]} for the payslips still in preparation."""
        slips = self.filtered(lambda s: s.state in ('draft', 'verify')).sudo()
        found = {slip.id: [] for slip in slips}
        if not slips:
            return found
        Warning_ = self.env['ncollection.payroll.warning']
        controls = Warning_._nc_controls()

        def add(slip, key, hint=''):
            if key in controls:
                found[slip.id].append((controls[key].with_env(self.env), hint))
        employees = slips.employee_id
        first, last = min(slips.mapped('date_from')), max(slips.mapped('date_to'))
        others = slips.search([('employee_id', 'in', employees.ids), ('state', '!=', 'cancel'),
                               ('credit_note', '=', False), ('date_to', '>=', first), ('date_from', '<=', last)])
        leaves = self.env['hr.leave'].sudo().search([
            ('employee_id', 'in', employees.ids), ('state', 'in', ('confirm', 'validate1')),
            ('request_date_from', '<=', last), ('request_date_to', '>=', first)])
        entries = self.env['hr.work.entry'].sudo().search([
            ('employee_id', 'in', employees.ids), ('date', '>=', first), ('date', '<=', last)])
        for slip in slips:
            employee, contract, company = slip.employee_id, slip.contract_id, slip.company_id
            inside = entries.filtered(lambda e, s=slip: e.employee_id == s.employee_id
                                      and s.date_from <= e.date <= s.date_to)
            net = slip._nc_net()
            if slip.line_ids and net < 0:
                add(slip, 'negative')
            elif slip.line_ids and slip.currency_is_zero(net):
                add(slip, 'zero')
            if not slip.credit_note and others.filtered(
                    lambda o, s=slip: o != s and o.employee_id == s.employee_id and o.company_id == s.company_id
                    and o.date_from <= s.date_to and o.date_to >= s.date_from):
                add(slip, 'duplicate')
            opening = company.nc_payroll_first_month
            if opening and slip.date_from < opening.replace(day=1):
                add(slip, 'early')
            run = slip.payslip_run_id
            if run and (run.date_start, run.date_end) != (slip.date_from, slip.date_to):
                add(slip, 'period')
            start, end = contract.contract_date_start, contract.contract_date_end
            if not contract or not start or start > slip.date_to or (end and end < slip.date_from):
                add(slip, 'contract_period')
            if not employee.active:
                add(slip, 'archived')
            if inside.filtered(lambda e: e.state == 'conflict'):
                add(slip, 'conflict')
            if leaves.filtered(lambda lv, s=slip: lv.employee_id == s.employee_id
                               and lv.request_date_from <= s.date_to and lv.request_date_to >= s.date_from):
                add(slip, 'leave_waiting')
            if slip._nc_outdated(inside):
                add(slip, 'outdated')
            if not employee.bank_account_ids:
                add(slip, 'no_bank')
            elif not all(employee.bank_account_ids.mapped('allow_out_payment')):
                add(slip, 'untrusted')
            if company.nc_payslip_send != 'never' and not slip._nc_send_address():
                add(slip, 'no_email')
            if slip.nc_unverified_parameters:
                add(slip, 'unverified')
        for control in Warning_._nc_own_controls('hr.payslip'):
            matched = self._nc_run_control(control, [('id', 'in', slips.ids)])
            for slip in matched if matched._name == self._name else ():      # a broken filter: told on the dashboard
                found[slip.id].append((control, ''))
        for rows in found.values():
            rows.sort(key=lambda row: RANK[row[0].level])
        return found

    def currency_is_zero(self, amount):
        return (self.company_id or self.env.company).currency_id.is_zero(amount)

    @api.model
    def _nc_run_control(self, control, extra=()):
        """A filter that stopped working (a removed field) or a field the user may not read never breaks a screen."""
        try:
            with self.env.cr.savepoint():
                return control._nc_find(extra)
        except AccessError:
            return self.env[control.target]
        except Exception:                                                   # pylint: disable=broad-except
            return control

    def _nc_outdated(self, entries):
        """Something the figures come from changed after the payslip was computed."""
        moment = self.nc_computed_on
        if not moment or not self.line_ids:
            return False
        sources = [self.contract_id, entries] + [
            self.env['ncollection.payroll.adjustment'].sudo().search([('employee_id', '=', self.employee_id.id)]),
            self.env['ncollection.payroll.loan'].sudo().search([('employee_id', '=', self.employee_id.id)]),
            self.env['hr.leave'].sudo().search([
                ('employee_id', '=', self.employee_id.id), ('request_date_from', '<=', self.date_to),
                ('request_date_to', '>=', self.date_from), ('state', 'in', ('validate', 'refuse', 'cancel'))]),
            self.employee_id.sudo().version_ids.filtered(
                lambda v: self.date_from <= v.date_version <= self.date_to), self.nc_parameter_ids]
        return any(date and date > moment for records in sources for date in records.mapped('write_date'))

    def compute_sheet(self):
        result = super().compute_sheet()
        # one second later than this transaction: what it wrote itself (work times, installments) is not a change
        moment = self.env.cr.now().replace(microsecond=0) + timedelta(seconds=1)
        self.sudo().nc_computed_on = moment
        return result

    def action_nc_open_employee(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'hr.employee', 'res_id': self.employee_id.id,
                'view_mode': 'form', 'views': [(False, 'form')]}

    def action_nc_open_parameters(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._('Parameters to verify'),
                'res_model': 'ncollection.payroll.parameter', 'view_mode': 'list,form',
                'views': [(False, 'list'), (False, 'form')],
                'domain': [('id', 'in', self.nc_parameter_ids.filtered(lambda p: not p.verified).ids)]}


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    nc_warning_count = fields.Integer(compute='_compute_nc_warning_count', string='Payslips with warnings')
    nc_blocked_count = fields.Integer(compute='_compute_nc_warning_count', string='Payslips to correct')

    @api.depends('slip_ids.nc_warning_count')
    def _compute_nc_warning_count(self):
        for run in self:
            slips = run.slip_ids.filtered('nc_warning_count')
            run.nc_warning_count = len(slips)
            run.nc_blocked_count = len(slips.filtered('nc_warning_danger'))

    def action_nc_warnings(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._('Payslips with warnings'),
                'res_model': 'hr.payslip', 'view_mode': 'list,form',
                'domain': [('id', 'in', self.slip_ids.filtered('nc_warning_count').ids)]}
