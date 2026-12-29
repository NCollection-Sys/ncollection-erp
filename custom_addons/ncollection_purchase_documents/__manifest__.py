# pylint: disable=manifest-required-author
# (proprietary NCollection module — same exemption the other ncollection_* modules carry.)
{
    'name': 'NCollection Purchase Documents',
    'version': '19.0.1.9.0',
    'category': 'Inventory/Purchase',
    'summary': 'Purchase opens on Vendor Bills; Duplicate; Files; View / Preview = the printed document',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # `purchase` + `account` (its Vendor Bills menu is Odoo's own vendor-bill action) + the shared mixins of
    # ncollection_core. No model, no ACL and no route of its own.
    # auto_install: every tenant that has Purchase gets it with no plan/catalog entry.
    'depends': ['purchase', 'account', 'ncollection_core'],
    'data': [
        'security/ir.model.access.csv',
        'views/purchase_order_views.xml',
        'views/purchase_order_line_pricing.xml',
        'report/order_discount_summary.xml',
        'report/order_print_title.xml',
        'report/order_print_settings.xml',
        'views/order_print_setting_views.xml',
        'views/document_filenames.xml',
        'views/business_settings_views.xml',
        'views/vendor_portal.xml',
        'views/purchase_accrual_views.xml',
        'data/document_types.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_purchase_documents/static/src/order_line_columns.xml',
        ],
    },
    'auto_install': True,
}
