# -*- coding: utf-8 -*-
{
    'name': 'Payroll - Egypt',
    'summary': 'Egypt social insurance (Law 148/2019) and salary income tax (Law 91/2005 as amended by Law 7/2024) '
               'on dated, verifiable parameters',
    'version': '19.0.1.2.0',
    'category': 'Payroll/Localization',
    'license': 'LGPL-3',
    'author': 'NCollection',
    'depends': ['ncollection_payroll'],
    # offered to plans / tenants as an explicit add-on (legal parameters ship UNVERIFIED and block approval)
    'nc_catalog': {'offer': True, 'countries': ['EG']},
    'data': ['data/egypt_payroll_data.xml'],
}
