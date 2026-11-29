# pylint: disable=manifest-required-author
# (proprietary NCollection module — same exemption the other ncollection_* modules carry.)
{
    'name': 'NCollection Contacts',
    'version': '19.0.1.0.0',
    'category': 'Sales/CRM',
    'summary': 'Social media profiles (LinkedIn, Facebook, Instagram, X) on contacts and in the Excel import template',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # Four plain fields on res.partner (people and companies), normalised and validated server-side (http / https
    # links or a profile handle; never a script URL, never a spreadsheet formula), shown as safe links. Odoo's own
    # import template for contacts is replaced by the same workbook with the four columns right after Website; import
    # maps by HEADER, so an older file still imports. auto_install: every tenant with Contacts gets it.
    'depends': ['contacts', 'ncollection_core'],
    'data': [
        'views/res_partner_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': True,
}
