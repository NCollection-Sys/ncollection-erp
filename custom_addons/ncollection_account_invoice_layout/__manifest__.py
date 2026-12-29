# pylint: disable=manifest-required-author
# (proprietary NCollection module — same exemption the other ncollection_* modules carry.)
{
    'name': 'NCollection Invoice Layout & Calculations',
    'version': '19.0.1.11.0',
    'category': 'Accounting',
    'summary': 'Invoice line columns, fixed / percentage discounts, editable Amount and Total, '
    'invoice-level charges and discounts, discount totals',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # Design record and worked examples: docs/markdown/INVOICE_LAYOUT_AND_CALCULATIONS.md.
    # Every figure comes from Odoo's own tax engine (account.tax._add_tax_details_in_base_line), never from a second
    # formula.
    'depends': ['account', 'ncollection_account_core'],
    'post_init_hook': 'post_init_hook',
    'data': [
        'security/ir.model.access.csv',
        'security/rules.xml',
        'views/account_move_views.xml',
        'views/adjustment_views.xml',
        'views/order_charges_views.xml',
        'views/form_layout_views.xml',
        'views/calculation_rules_views.xml',
        'views/column_preference_views.xml',
        'report/invoice_adjustments.xml',
        'report/invoice_product_image.xml',
        'report/invoice_modern.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_account_invoice_layout/static/src/invoice_lines.scss',
            'ncollection_account_invoice_layout/static/src/column_arrange.js',
            'ncollection_account_invoice_layout/static/src/line_tools.js',
            'ncollection_account_invoice_layout/static/src/line_tools.xml',
            'ncollection_account_invoice_layout/static/src/column_arrange.xml',
            'ncollection_account_invoice_layout/static/src/commercial_lines.js',
            'ncollection_account_invoice_layout/static/src/field_manager/field_manager.js',
            'ncollection_account_invoice_layout/static/src/field_manager/field_manager.xml',
            'ncollection_account_invoice_layout/static/src/field_manager/field_manager.scss',
        ],
    },
}
