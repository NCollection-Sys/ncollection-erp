# -*- coding: utf-8 -*-
"""Payroll phase 2 on an installed database: the end-of-service, leave and provision rules join the NCollection base
structure. They give no figure until somebody asks for them (a company benefit on a contract, an annual leave type or a
provision in Payroll Settings), so existing payslips compute as before. The two paying rules start with the accounts of
the bonus rule, company by company; the provisions get theirs in Payroll Settings. Nothing a tenant set is changed."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    ref = env.ref
    structure = ref('ncollection_payroll.structure_base', raise_if_not_found=False)
    source = ref('ncollection_payroll.rule_bonus', raise_if_not_found=False)
    for name in ('rule_eos', 'rule_leave_pay', 'rule_eos_provision', 'rule_leave_provision'):
        rule = ref('ncollection_payroll.' + name, raise_if_not_found=False)
        if structure and rule and rule not in structure.rule_ids:
            structure.rule_ids = [(4, rule.id)]
        if not rule or not source or name.endswith('_provision'):
            continue
        for company in env['res.company'].search([]):
            target, origin = rule.with_company(company), source.with_company(company)
            if not target.account_debit and not target.account_credit:
                target.write({'account_debit': origin.account_debit.id, 'account_credit': origin.account_credit.id})
