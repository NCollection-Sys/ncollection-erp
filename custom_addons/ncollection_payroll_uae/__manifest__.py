# -*- coding: utf-8 -*-
{
    'name': 'Payroll - United Arab Emirates',
    'summary': 'UAE end-of-service gratuity, pension of UAE citizens, overtime and sick-leave tiers on dated, '
               'verifiable parameters, and the WPS salary information file',
    'version': '19.0.1.5.0',
    'category': 'Payroll/Localization',
    'license': 'LGPL-3',
    'author': 'NCollection',
    'depends': ['ncollection_payroll'],
    # offered to plans / tenants as an explicit add-on (legal parameters ship UNVERIFIED and block approval)
    'nc_catalog': {'offer': True, 'countries': ['AE']},
    'data': ['data/uae_payroll_data.xml', 'data/warning_data.xml', 'views/wps_views.xml'],
}
