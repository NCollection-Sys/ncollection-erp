# -*- coding: utf-8 -*-
{
    'name': 'NCollection Payroll',
    'summary': 'Community payroll on OCA payroll: loans, advances, overtime, unpaid leave, batch approval, '
               'salary journal, payroll register, dated localization parameters',
    'version': '19.0.1.3.0',
    'category': 'Payroll',
    'license': 'LGPL-3',
    'author': 'NCollection',
    # OCA payroll + payroll_account (LGPL-3, OCA/payroll 19.0 pinned in repos.yml) own the payslip engine and the
    # journal entry. Odoo's own Payroll is Enterprise-only and is NOT used. Decision: docs/markdown/PAYROLL.md.
    'depends': ['payroll', 'payroll_account', 'hr_attendance', 'hr_holidays', 'ncollection_core'],
    'data': [
        'security/ir.model.access.csv',
        'security/payroll_rules.xml',
        'data/payroll_data.xml',
        'views/payroll_views.xml',
    ],
}
