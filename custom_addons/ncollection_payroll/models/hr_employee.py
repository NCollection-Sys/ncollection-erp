# -*- coding: utf-8 -*-
from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    # Salary confidentiality (security review MEDIUM): a Payroll OFFICER sees an employee's payroll only when it is
    # the officer's own, the officer manages the employee's department, or a payroll MANAGER assigned the officer here.
    # OCA's rule also opened every employee WITHOUT a department to every officer - in a small company, all salaries.
    nc_payroll_officer_ids = fields.Many2many(
        'res.users', 'ncollection_payroll_officer_employee_rel', 'employee_id', 'user_id',
        string='Payroll officers', groups='payroll.group_payroll_manager',
        domain=lambda self: [('all_group_ids', 'in', self.env.ref('payroll.group_payroll_user').id)],
        help='Payroll officers who may prepare this employee\'s payroll. Payroll managers see every employee.')
