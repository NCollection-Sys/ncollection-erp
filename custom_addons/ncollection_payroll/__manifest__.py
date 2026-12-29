# -*- coding: utf-8 -*-
{
    'name': 'Payroll',
    'summary': 'Community payroll on OCA payroll: loans, advances, bonuses, deductions, overtime, unpaid and sick '
               'leave, end of service, leave provision, social insurance, batch approval, salary payment and bank '
               'file, dashboard, dated localization parameters',
    'version': '19.0.1.12.0',
    'category': 'Payroll',
    'license': 'LGPL-3',
    'author': 'NCollection',
    # OCA payroll + payroll_account (LGPL-3, OCA/payroll 19.0 pinned in repos.yml) own the payslip engine and the
    # journal entry. Odoo's own Payroll is Enterprise-only and is NOT used. Decision: docs/markdown/PAYROLL.md.
    'depends': ['payroll', 'payroll_account', 'hr_attendance', 'hr_holidays', 'hr_work_entry_holidays',
                'ncollection_core'],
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
        'data/warning_data.xml',
        'data/country_data.xml',
        'views/payroll_views.xml',
        'views/workdays_views.xml',
        'views/adjustment_views.xml',
        'views/payment_views.xml',
        'views/dashboard_views.xml',
        'views/settings_views.xml',
        'views/benefit_views.xml',
        'views/report_payslip.xml',
        'views/payslip_layout_views.xml',
        'views/menus.xml',
        'views/warning_views.xml',
    ],
    'assets': {
        'web.assets_backend': ['ncollection_payroll/static/src/dashboard/*'],
    },
}
