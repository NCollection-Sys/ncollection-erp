# -*- coding: utf-8 -*-
{
    'name': 'Payroll - United Arab Emirates',
    'summary': 'UAE end-of-service gratuity (Federal Decree-Law 33/2021, Art. 51) on dated, verifiable parameters',
    'version': '19.0.1.2.0',
    'category': 'Payroll/Localization',
    'license': 'LGPL-3',
    'author': 'NCollection',
    'depends': ['ncollection_payroll'],
    # offered to plans / tenants as an explicit add-on (legal parameters ship UNVERIFIED and block approval)
    'nc_catalog': {'offer': True, 'countries': ['AE']},
    'data': ['data/uae_payroll_data.xml'],
}
