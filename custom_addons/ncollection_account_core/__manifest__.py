# -*- coding: utf-8 -*-
{
    'name': 'NCollection Account Core',
    'version': '19.0.1.32.0',
    'category': 'Accounting/Accounting',
    'summary': 'Shared financial base: SaaS config surface, subscription '
               'restriction hooks, common mixins and the accounting engine '
               'baseline + boundary guard for the ncollection_account_* family',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # F1-T01 (FINANCIAL_PLATFORM_ARCHITECTURE.md §7): the thin base layer between
    # Odoo's `account` engine and the rest of the financial platform. It depends
    # on:
    #   - account         : the Odoo accounting engine it extends (never
    #                       replaces — Odoo owns posting/journals/taxes).
    #   - ncollection_core : home of the tenant-side license machinery (#11) —
    #                       ncollection.workspace.config + the Ring-2 ORM
    #                       enforcer. The subscription-restriction mixin READS
    #                       that config (never a second enforcement path), so it
    #                       needs core installed. core ships in every tenant
    #                       (CORE_TENANT_MODULES), so this adds no new footprint.
    'depends': ['account', 'auth_totp_portal', 'ncollection_core'],
    # F1-T02: codify the fiscal-year baseline (31 Dec) on the tenant company at
    # provisioning via a post_init hook (hooks.py -> res.company). It only sets
    # Odoo's own native fields — no fiscal-year model, no posting/tax logic
    # (FPA §4/§6). The engine-boundary guard lives in tests/test_engine_boundary.
    'data': [
        'security/platform_capabilities.xml',
        'security/ir.model.access.csv',
        'security/print_setting_rules.xml',
        # #474: the single financial application, named "Accounting".
        # #474: readonly < user < manager, so an accounting Administrator can
        # actually READ the native reports (measured: they could not).
        'views/accounting_security.xml',
        'views/accounting_app_menus.xml',
        # Custom print title of ONE invoice (presentation only; the stock heading is the default).
        'views/account_move_views.xml',
        'views/account_move_duplicate.xml',
        'views/account_move_partner_roles.xml',
        # Files / View / Edit, payment status, payment allocation + Print Receipt (models/account_payment.py).
        'views/payment_workflow_views.xml',
        'views/financial_palette_views.xml',
        'views/financial_appearance_views.xml',
        'views/edit_action_label_views.xml',
        'views/account_group_views.xml',
        'views/vat_settlement_views.xml',
        'views/vat_position_detail_views.xml',
        'views/move_print_setting_views.xml',
        'views/print_settings_any_layout.xml',
        'views/register_descriptor_views.xml',
        # Settings > Accounting Defaults: the default accounts Community already has, reachable by the Owner.
        'views/accounting_defaults_views.xml',
        'views/business_settings_views.xml',
        'views/duplicate_records_views.xml',
        'report/invoice_title.xml',
        # The kinds of printed document a stamp can be scoped to: invoices, bills, credit notes, payment receipts.
        'data/document_types.xml',
        # Accounting > Configuration > Document Stamps: the stamp of invoices, bills, credit notes and receipts.
        'views/accounting_stamps.xml',
        'report/invoice_payment_status.xml',
        'report/payment_receipt.xml',
        'report/document_filenames.xml',
        'views/vendor_portal_digest.xml',
        'views/qr_code_templates.xml',
    ],
    'post_init_hook': 'post_init_hook',
    # Document lines of invoices, bills, sales and purchase orders: column separators and the product image preview.
    'assets': {
        'web.assets_backend': [
            'ncollection_account_core/static/src/document_lines/document_lines.scss',
            'ncollection_account_core/static/src/document_lines/product_image.js',
            'ncollection_account_core/static/src/document_lines/product_image.xml',
            'ncollection_account_core/static/src/fin_palette/fin_palette.scss',
            'ncollection_account_core/static/src/fin_palette/fin_palette.js',
            'ncollection_account_core/static/src/fin_palette/fin_palette.xml',
            'ncollection_account_core/static/src/move_statusbar/move_statusbar.js',
            'ncollection_account_core/static/src/txn_type/txn_type.js',
            'ncollection_account_core/static/src/txn_type/txn_type.xml',
            'ncollection_account_core/static/src/account_group/coa_tree.js',
            'ncollection_account_core/static/src/account_group/coa_tree.xml',
            'ncollection_account_core/static/src/account_group/coa_tree.scss',
            'ncollection_account_core/static/src/account_group/account_list.js',
            'ncollection_account_core/static/src/account_group/account_list.xml',
        ],
    },
    # Scaffold: the load-bearing deliverable is the shared AbstractModel mixin
    # (models/account_mixin.py). It is abstract (no records) and there is no
    # concrete model yet, so there is deliberately no security/ir.model.access
    # or view data. The "SaaS Configuration / Configuration UI" responsibility
    # (FPA §7) is acknowledged and DEFERRED to the first downstream consumer that
    # needs a real setting — see README.rst.
    # DEPENDENCY-ONLY, deliberately (#467). Every ncollection_account_* sibling
    # gained 'application': True so a SaaS operator can license it from the plan
    # module picker; this one does NOT. It ships no menu, no action and no
    # concrete model, so offering it as a plan choice would present a checkbox
    # that changes nothing an operator can see — while every module that needs
    # it already pulls it in as a dependency, and Ring 1 expands the dependency
    # closure at read time, so licensing a sibling licenses this too.
    # installable/application/auto_install stay omitted: each would only repeat
    # an Odoo default (True / False / False).
}
