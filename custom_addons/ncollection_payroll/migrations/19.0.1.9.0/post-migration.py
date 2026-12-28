# -*- coding: utf-8 -*-
"""Payroll phase 1 on an installed database: the new rules exist (new ``noupdate`` records are created by the upgrade)
but no structure uses them and they have no account. They join the NCollection base structure, and take the account of
the closest existing rule, company by company, so a confirmed payslip stays balanced. Nothing a tenant set is changed:
their own structures, rates and accounts stay as they are."""
from odoo import SUPERUSER_ID, api

NEW = {      # new rule -> rule whose accounts it starts with
    'rule_overtime_night': 'rule_overtime', 'rule_overtime_rest': 'rule_overtime', 'rule_bonus': 'rule_overtime',
    'rule_sick': 'rule_unpaid', 'rule_deduction': 'rule_unpaid'}


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    structure = env.ref('ncollection_payroll.structure_base', raise_if_not_found=False)
    for name, model in NEW.items():
        rule = env.ref('ncollection_payroll.' + name, raise_if_not_found=False)
        source = env.ref('ncollection_payroll.' + model, raise_if_not_found=False)
        if not rule:
            continue
        if structure and rule not in structure.rule_ids:
            structure.rule_ids = [(4, rule.id)]
        for company in env['res.company'].search([]) if source else []:
            target, origin = rule.with_company(company), source.with_company(company)
            if not target.account_debit and not target.account_credit:
                target.write({'account_debit': origin.account_debit.id, 'account_credit': origin.account_credit.id})
