# -*- coding: utf-8 -*-
"""A Payroll OFFICER never widens their own payroll scope.

The officer rules (security/payroll_rules.xml) open an employee's payroll through the employee's user, the manager of
the employee's department, or an explicit assignment. An officer is also an HR officer, who edits departments, employees
and their users - so those edits are checked here, on every model that can change the answer."""
from contextlib import contextmanager

from odoo import api, models
from odoo.exceptions import AccessError

_NEW_HIRE = object()          # context value only this module can produce: an RPC caller has no way to send it
_FREE = ('payroll.group_payroll_manager', 'hr.group_hr_manager', 'ncollection_core.group_tenant_admin')


@contextmanager
def _same_scope(env):
    """Refuse the change made inside when it opens the payroll of one more EXISTING employee to the caller."""
    user = env.user
    if env.su or env.context.get('nc_payroll_new_hire') is _NEW_HIRE or not user.has_group('payroll.group_payroll_user') or any(user.has_group(group) for group in _FREE):
        yield
        return
    Employee = env['hr.employee'].sudo().with_context(active_test=False)
    scope = [('company_id', 'in', user.company_ids.ids), '|', '|', ('user_id', '=', user.id),
             ('nc_payroll_officer_ids', 'in', user.id), ('department_id.manager_id.user_id', '=', user.id)]
    before = Employee.search(scope)
    yield
    env.flush_all()
    more = Employee.search(scope) - before
    if more:
        raise AccessError(env._(
            "This change would give you access to the salaries of other employees. Ask a Payroll Manager to make it."))


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    def write(self, vals):
        if 'manager_id' not in vals:
            return super().write(vals)
        with _same_scope(self.env):
            return super().write(vals)


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        # a new hire has no payroll yet: an officer may place them in their own department
        employees = super(HrEmployee, self.with_context(nc_payroll_new_hire=_NEW_HIRE)).create(vals_list)
        return employees.with_env(self.env)

    def write(self, vals):
        if not {'user_id', 'department_id', 'resource_id', 'version_id'} & set(vals):
            return super().write(vals)
        with _same_scope(self.env):
            return super().write(vals)


class HrVersion(models.Model):
    _inherit = 'hr.version'

    @api.model_create_multi
    def create(self, vals_list):
        if not any(vals.get('department_id') for vals in vals_list):
            return super().create(vals_list)
        with _same_scope(self.env):
            return super().create(vals_list)

    def write(self, vals):
        if not {'department_id', 'employee_id', 'date_version'} & set(vals):
            return super().write(vals)
        with _same_scope(self.env):
            return super().write(vals)


class ResourceResource(models.Model):
    _inherit = 'resource.resource'

    def write(self, vals):
        if 'user_id' not in vals:
            return super().write(vals)
        with _same_scope(self.env):
            return super().write(vals)
