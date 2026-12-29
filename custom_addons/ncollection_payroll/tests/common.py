# -*- coding: utf-8 -*-
"""Synthetic payroll fixture: one company, salary journal and accounts, two employees, the NC base structure.
No real person, no real salary."""
from datetime import date

from odoo import Command
from odoo.tests import TransactionCase


class PayrollCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, no_reset_password=True))
        cls.company = cls.env.company
        Account = cls.env['account.account']
        cls.acc_expense = Account.create({'name': 'Salary expense (test)', 'code': 'TSALX', 'account_type': 'expense'})
        cls.acc_payable = Account.create({'name': 'Salary payable (test)', 'code': 'TSALP',
                                          'account_type': 'liability_current'})
        cls.acc_loan = Account.create({'name': 'Employee loans (test)', 'code': 'TLOAN',
                                       'account_type': 'asset_current'})
        cls.journal = cls.env['account.journal'].create({'name': 'Salaries (test)', 'code': 'TSAL', 'type': 'general'})
        cls.company.nc_payroll_journal_id = cls.journal
        cls.company.nc_payroll_second_approver = True      # the strict choice; test_payroll_one_person is the default
        ref = cls.env.ref
        for code in ('rule_basic', 'rule_housing', 'rule_transport', 'rule_other_alw', 'rule_overtime',
                     'rule_overtime_night', 'rule_overtime_rest', 'rule_bonus'):
            ref('ncollection_payroll.' + code).write({'account_debit': cls.acc_expense.id})
        for code in ('rule_unpaid', 'rule_sick', 'rule_deduction'):
            ref('ncollection_payroll.' + code).write({'account_debit': cls.acc_expense.id})
        for code in ('rule_loan', 'rule_advance'):
            ref('ncollection_payroll.' + code).write({'account_debit': cls.acc_loan.id})
        ref('ncollection_payroll.rule_net').write({'account_credit': cls.acc_payable.id})
        cls.structure = ref('ncollection_payroll.structure_base')
        cls.employee = cls._employee('Test Employee A', 9000.0, housing=3000.0, transport=600.0)
        cls.employee_b = cls._employee('Test Employee B', 6000.0)
        Users = cls.env['res.users']
        base = ref('base.group_user')
        cls.payroll_user = Users.create({'name': 'Payroll Officer T', 'login': 'pay_officer_t',
                                         'group_ids': [Command.set((base | ref('payroll.group_payroll_user')).ids)]})
        cls.payroll_manager = Users.create({'name': 'Payroll Manager T', 'login': 'pay_manager_t', 'group_ids': [
            Command.set((base | ref('payroll.group_payroll_manager') | ref('account.group_account_manager')).ids)]})
        cls.payroll_manager2 = Users.create({'name': 'Payroll Manager T2', 'login': 'pay_manager_t2', 'group_ids': [
            Command.set((base | ref('payroll.group_payroll_manager') | ref('account.group_account_manager')).ids)]})
        cls.plain = Users.create({'name': 'Plain Employee T', 'login': 'plain_t',
                                  'group_ids': [Command.set(base.ids)]})
        # the officer prepares A and B (explicit grant; an unassigned employee is out of the officer's scope)
        (cls.employee | cls.employee_b).nc_payroll_officer_ids = [Command.set([cls.payroll_user.id])]
        cls.period = (date(2026, 11, 1), date(2026, 11, 30))

    @classmethod
    def _employee(cls, name, wage, housing=0.0, transport=0.0):
        employee = cls.env['hr.employee'].create({'name': name, 'company_id': cls.env.company.id})
        employee.version_id.write({
            'contract_date_start': date(2025, 1, 1), 'wage': wage, 'struct_id': cls.structure.id,
            'nc_housing_allowance': housing, 'nc_transport_allowance': transport})
        return employee

    def _slip(self, employee=None, period=None, run=None):
        employee = employee or self.employee
        date_from, date_to = period or self.period
        slip = self.env['hr.payslip'].create({
            'employee_id': employee.id, 'contract_id': employee.version_id.id, 'struct_id': self.structure.id,
            'date_from': date_from, 'date_to': date_to, 'payslip_run_id': run.id if run else False})
        slip.compute_sheet()
        return slip

    @staticmethod
    def _line(slip, code):
        return sum(slip.line_ids.filtered(lambda ln: ln.code == code).mapped('total'))
