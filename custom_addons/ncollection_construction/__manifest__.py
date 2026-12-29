# -*- coding: utf-8 -*-
# pylint: disable=manifest-required-author
# (proprietary NCollection module — same exemption the other ncollection_* modules carry.)
{
    'name': 'Construction',
    'version': '19.0.1.4.0',
    'category': 'Construction',
    'summary': 'Contracts, BOQ, certificates, subcontractors, site costs and quality for contracting companies',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # ONE application, one licence. Project and Invoicing are what every contract needs and are declared; Purchase,
    # Inventory, Timesheets, CRM, Sales and Payroll are reached only when they are installed (never a dependency, so
    # Construction never licenses or installs them). docs/markdown/CONSTRUCTION.md has the full list.
    'depends': ['project_account', 'account', 'mail', 'portal', 'ncollection_core', 'ncollection_branding',
                'ncollection_account_core'],
    'external_dependencies': {'python': ['openpyxl', 'xlsxwriter']},
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        'security/rules.xml',
        'data/sequences.xml',
        'data/approval_rules.xml',
        'data/project_types.xml',
        'data/guarantees.xml',
        'report/templates.xml',
        'report/reports.xml',
        'views/actions.xml',
        'views/project_views.xml',
        'views/contract_views.xml',
        'views/execution_views.xml',
        'views/quality_views.xml',
        'views/material_views.xml',
        'views/finance_views.xml',
        'views/guarantee_views.xml',
        'views/config_views.xml',
        'views/wizard_views.xml',
        'views/menus.xml',
        'views/portal_templates.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_construction/static/src/**/*',
        ],
    },
    'application': True,        # never auto_install: it exists in a workspace only when its plan names it
}
