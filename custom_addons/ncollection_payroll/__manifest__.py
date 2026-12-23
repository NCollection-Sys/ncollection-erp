# -*- coding: utf-8 -*-
{
    'name': 'Payroll',
    'summary': 'Community payroll on OCA payroll: loans, advances, overtime, unpaid leave, batch approval, '
               'salary journal, payroll register, dated localization parameters',
    'version': '19.0.1.8.0',
    'category': 'Payroll',
    'license': 'LGPL-3',
    'author': 'NCollection',
    # OCA payroll + payroll_account (LGPL-3, OCA/payroll 19.0 pinned in repos.yml) own the payslip engine and the
    # journal entry. Odoo's own Payroll is Enterprise-only and is NOT used. Decision: docs/markdown/PAYROLL.md.
    'depends': ['payroll', 'payroll_account', 'hr_attendance', 'hr_holidays', 'ncollection_core'],
    # Platform catalog (ncollection_subscription/models/module_discovery.py): offered to plans and tenants as THE
    # Payroll application; OCA's bare engine is its dependency and is no longer offered on its own.
    'application': True,
    'post_init_hook': 'post_init_hook',
    'images': ['static/description/icon.png'],
    'nc_catalog': {'offer': True, 'replaces': ['payroll']},
    'data': [
        'security/ir.model.access.csv',
        'security/payroll_rules.xml',
        'data/payroll_data.xml',
        'views/payroll_views.xml',
    ],
}
