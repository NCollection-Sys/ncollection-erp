# pylint: disable=manifest-required-author
{
    'name': 'NCollection Purchase Charges',
    'version': '19.0.1.0.0',
    'category': 'Inventory/Purchase',
    'summary': 'Document charges and discounts on RFQs and purchase orders, billed once over all partial bills',
    'author': 'NCollection',
    'license': 'LGPL-3',
    # A bridge, the purchase twin of ncollection_sale_charges.
    'depends': ['ncollection_purchase_documents', 'ncollection_account_invoice_layout'],
    'data': [
        'security/ir.model.access.csv',
        'views/purchase_order_views.xml',
        'report/purchase_order_charges.xml',
    ],
    'auto_install': True,
}
