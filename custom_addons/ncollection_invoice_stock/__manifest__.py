# pylint: disable=manifest-required-author
# (C8101 wants the OCA as author; this is a proprietary NCollection module.)
{
    'name': 'NCollection Direct Invoice Stock',
    'version': '19.0.1.5.0',
    'summary': 'Direct invoices and vendor bills (no sales / purchase order) move real stock, per company, opt-in',
    'category': 'Accounting/Accounting',
    'license': 'LGPL-3',
    'author': 'NCollection',
    'depends': ['account', 'stock_account'],
    'data': [
        'security/ir.model.access.csv',
        'security/security.xml',
        'views/res_company_views.xml',
        'views/account_move_views.xml',
        'views/history_views.xml',
        'views/stock_event_views.xml',
    ],
    'auto_install': ['account', 'stock_account'],
}
