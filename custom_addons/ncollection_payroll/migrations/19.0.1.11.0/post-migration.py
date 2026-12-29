# -*- coding: utf-8 -*-
"""Payroll phase 3 on an installed database: the new rules join the NCollection base structure with the accounts of
the bonus / deduction rule, company by company. A company that already confirmed payslips keeps paying whole months
until a payroll manager chooses otherwise in Payroll Settings: an upgrade never changes a salary."""
from odoo import SUPERUSER_ID, api

from odoo.addons.ncollection_payroll.hooks import set_time_types


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {'active_test': False})
    set_time_types(env)
    structure = env.ref('ncollection_payroll.structure_base', raise_if_not_found=False)
    for name, like in (('rule_prorata', 'rule_basic'), ('rule_extra', 'rule_bonus'), ('rule_premium', 'rule_bonus'),
                       ('rule_late_leave', 'rule_unpaid')):
        rule = env.ref('ncollection_payroll.' + name, raise_if_not_found=False)
        source = env.ref('ncollection_payroll.' + like, raise_if_not_found=False)
        if structure and rule and rule not in structure.rule_ids:
            structure.rule_ids = [(4, rule.id)]
        if not rule or not source:
            continue
        for company in env['res.company'].search([]):
            target, origin = rule.with_company(company), source.with_company(company)
            if not target.account_debit and not target.account_credit:
                target.write({'account_debit': origin.account_debit.id, 'account_credit': origin.account_credit.id})
    country, tax = (env.ref('ncollection_payroll.' + name, raise_if_not_found=False)
                    for name in ('structure_country', 'rule_income_tax'))
    if country and tax and tax not in country.rule_ids:
        country.rule_ids = [(4, tax.id)]
    paid = env['hr.payslip'].search([('state', '=', 'done')]).company_id
    paid.write({'nc_part_month': 'full'})
