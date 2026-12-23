# pylint: disable=manifest-required-author
{
    'name': 'NCollection Sale Charges',
    'version': '19.0.1.0.0',
    'category': 'Sales/Sales',
    'summary': 'Document charges and discounts on quotations and sales orders, invoiced exactly once',
    'author': 'NCollection',
    'license': 'LGPL-3',
    # A bridge: the charge definitions and the calculation belong to the invoice layout (an Accounting companion),
    # which a Sales-only workspace does not have. It installs itself only where both exist.
    'depends': ['ncollection_sale_documents', 'ncollection_account_invoice_layout'],
    'data': [
        'security/ir.model.access.csv',
        'views/sale_order_views.xml',
        'report/sale_order_charges.xml',
    ],
    'auto_install': True,
}
