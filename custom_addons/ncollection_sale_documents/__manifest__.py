# pylint: disable=manifest-required-author
# (proprietary NCollection module — same exemption the other ncollection_* modules carry.)
{
    'name': 'NCollection Sale Documents',
    'version': '19.0.1.8.0',
    'category': 'Sales/Sales',
    'summary': 'Sales opens on Invoices; Duplicate; View / Preview that is the very PDF Print produces',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # `sale` + `account` (its Invoices menu is Odoo's own customer-invoice action) + the shared mixins of
    # ncollection_core. No model, no ACL and no route of its own.
    # auto_install: every tenant that has Sales gets it with no plan/catalog entry.
    'depends': ['sale', 'account', 'ncollection_core'],
    'data': [
        'security/ir.model.access.csv',
        'views/sale_order_views.xml',
        'views/sale_order_line_pricing.xml',
        'report/order_discount_summary.xml',
        'report/order_print_title.xml',
        'report/order_print_settings.xml',
        'views/order_print_setting_views.xml',
        'views/document_filenames.xml',
        'views/business_settings_views.xml',
        'views/vendor_portal.xml',
        'views/sale_accrual_views.xml',
        'data/document_types.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_sale_documents/static/src/order_line_columns.xml',
        ],
    },
    'auto_install': True,
}
