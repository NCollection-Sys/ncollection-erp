# -*- coding: utf-8 -*-
"""A Payroll OFFICER never widens their own payroll scope.

The officer rules (security/payroll_rules.xml) open an employee's payroll through the employee's user, the manager of
the employee's department, or an explicit assignment. An officer is also an HR officer, who edits departments,
employees, their versions and their users. So EVERY change an officer makes to those records is compared before /
after - never a list of field names: a default in the context, a contract template, the current version or an archived
one all move an employee as well."""
from contextlib import contextmanager

from odoo import api, models
from odoo.exceptions import AccessError

_NEW_HIRE = object()          # context value only this module can produce: an RPC caller has no way to send it
_FREE = ('payroll.group_payroll_manager', 'hr.group_hr_manager', 'ncollection_core.group_tenant_admin')


def _bound(env):
    """True when ``env.user`` is an officer whose own scope must not grow."""
    user = env.user
    return not env.su and user.has_group('payroll.group_payroll_user') and not any(
        user.has_group(group) for group in _FREE)


def _reach(env):
    """(employees whose payroll the user sees now, {(employee, version, date)} of the active versions - past, current
    or future - in a department the user manages)."""
    user = env.user
    env.flush_all()
    now = env['hr.employee'].sudo().with_context(active_test=False).search([
        ('company_id', 'in', user.company_ids.ids),
        '|', '|', ('user_id', '=', user.id), ('nc_payroll_officer_ids', 'in', user.id),
        ('department_id.manager_id.user_id', '=', user.id)])
    versions = env['hr.version'].sudo().search([
        ('active', '=', True), ('employee_id', '!=', False), ('department_id.manager_id.user_id', '=', user.id)])
    return set(now.ids), {(version.employee_id.id, version.id, version.date_version) for version in versions}


def _refuse_growth(env, before, new_hires=()):
    """Refuse when one more EXISTING employee opened to the user, now or on a later date."""
    after = _reach(env)
    grown = (after[0] - before[0]) | {row[0] for row in after[1] - before[1] if row[0] not in before[0]}
    if grown - set(new_hires):
        raise AccessError(env._(
            "This change would give you access to the salaries of other employees. Ask a Payroll Manager to make it."))


@contextmanager
def _same_scope(env):
    if env.context.get('nc_payroll_new_hire') is _NEW_HIRE or not _bound(env):
        yield           # inside the creation of an employee the creation itself compares, once, at its end
        return
    before = _reach(env)
    yield
    _refuse_growth(env, before)


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    def write(self, vals):
        with _same_scope(self.env):
            return super().write(vals)


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        if not _bound(self.env) or self.env.context.get('nc_payroll_new_hire') is _NEW_HIRE:
            return super().create(vals_list)
        # a new hire has no payroll yet: an officer may place them in their own department. Everybody ELSE the same
        # call touches (an update command inside child_ids, version_ids...) is compared as in any other change.
        before = _reach(self.env)
        employees = super(HrEmployee, self.with_context(nc_payroll_new_hire=_NEW_HIRE)).create(vals_list)
        _refuse_growth(self.env, before, employees.ids)
        return employees.with_env(self.env)

    def write(self, vals):
        with _same_scope(self.env):
            return super().write(vals)


class HrVersion(models.Model):
    _inherit = 'hr.version'

    @api.model_create_multi
    def create(self, vals_list):
        with _same_scope(self.env):
            return super().create(vals_list)

    def write(self, vals):
        with _same_scope(self.env):
            return super().write(vals)

    def unlink(self):
        with _same_scope(self.env):
            return super().unlink()


class ResourceResource(models.Model):
    _inherit = 'resource.resource'

    def write(self, vals):
        with _same_scope(self.env):
            return super().write(vals)
