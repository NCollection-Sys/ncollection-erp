{
    'name': 'NCollection Branding',
    'version': '19.0.1.36.0',
    'category': 'Theme/Customization',
    'summary': 'NCollection branding: system branding, tenant colours, document layout and stamps',
    'description': """
NCollection Branding
=====================
Applies NCollection corporate identity across the Odoo backend:

* Custom logo and favicon
* Custom browser title
* Theme color palette (primary, secondary, silver, background, text)
""",
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # base_setup: the Settings "About" view; http_routing: branded error
    # pages; auth_signup: the login page injects the reset-password / signup
    # links that P1-T14 relabels. All three are auto-installed core addons,
    # always present.
    # web_tour: DECLARED, not inherited (#472). models/res_users.py overrides
    # its `_compute_tour_enabled`, so web_tour must load BEFORE this module or
    # the super() call has nothing to reach. It is a core Odoo module that
    # `web` already pulls in — naming it adds no dependency, it fixes the order.
    'depends': ['web', 'web_tour', 'mail', 'base_setup', 'iap', 'http_routing', 'auth_signup'],
    # #472: existing users keep whatever web_tour computed at ITS install, and
    # the compute only fires on user creation — so a fresh install needs this
    # to reach the admin account that already exists.
    'post_init_hook': 'post_init_hook',
    'data': [
        'security/stamp_security.xml',
        'security/system_branding_security.xml',
        'security/ir.model.access.csv',
        'data/product_branding_data.xml',
        'views/product_branding_views.xml',
        'views/webclient_templates.xml',
        'views/login_templates.xml',
        'views/branding_theme_templates.xml',
        'views/component_playground.xml',
        'views/res_config_settings_views.xml',
        'views/http_error_templates.xml',
        'views/mail_layout_templates.xml',
        'views/document_stamp_views.xml',
        'views/print_settings_views.xml',
        'views/report_layout_templates.xml',
        'views/report_layout_modern.xml',
        'views/company_logo_templates.xml',
        'views/footer_zones_templates.xml',
        'data/dashboard_pdf.xml',
        'data/res_company_data.xml',
        'data/res_company_logo.xml',
        'data/system_parameters.xml',
        'views/vendor_templates.xml',
        'data/vendor_content.xml',
    ],
    'assets': {
        # The theme's font variables, set before Odoo's own defaults (backend, portal and report bundles alike).
        'web._assets_primary_variables': [
            ('before', 'web/static/src/scss/primary_variables.scss',
             'ncollection_branding/static/src/scss/fonts.variables.scss'),
            ('before', 'web/static/src/scss/primary_variables.scss',
             'ncollection_branding/static/src/scss/brand.variables.scss'),
        ],
        'web._assets_backend_helpers': [
            'ncollection_branding/static/src/scss/top_bar.variables.scss',
        ],
        'web.report_assets_common': [
            'ncollection_branding/static/src/scss/report_fonts.scss',
        ],
        'web.assets_backend': [
            # tokens.scss FIRST: the design-system token layer (:root semantic
            # tokens + back-compat aliases, UI-T01/#128) that every other sheet
            # consumes via var(--nc-*).
            'ncollection_branding/static/src/scss/tokens.scss',
            'ncollection_branding/static/src/scss/theme_colors.scss',
            'ncollection_branding/static/src/scss/fonts.scss',
            'ncollection_branding/static/src/scss/top_bar.scss',
            'ncollection_branding/static/src/scss/system_colors.scss',
            'ncollection_branding/static/src/scss/ui_kit.scss',
            # #474: backend form layout correction (side chatter vs form sheet).
            'ncollection_branding/static/src/scss/form_layout.scss',
            # Shared scroll contract for client-action roots (Home, hub, reports, dashboards).
            'ncollection_branding/static/src/scss/app_shell.scss',
            # Shared OWL component library (UI-T02/#129) + its dev playground.
            'ncollection_branding/static/src/components/components.scss',
            'ncollection_branding/static/src/components/playground.scss',
            'ncollection_branding/static/src/components/components.js',
            'ncollection_branding/static/src/components/components.xml',
            'ncollection_branding/static/src/components/playground.js',
            'ncollection_branding/static/src/components/playground.xml',
            'ncollection_branding/static/src/color_scheme/color_scheme.scss',
            'ncollection_branding/static/src/color_scheme/color_scheme.js',
            'ncollection_branding/static/src/color_scheme/color_scheme.xml',
            'ncollection_branding/static/src/js/chatter_room.js',
            'ncollection_branding/static/src/js/white_label.js',
            # Enterprise upsell closed (res_config_settings.py hides it; this keeps the widgets inert).
            'ncollection_branding/static/src/js/no_enterprise_upsell.js',
            'ncollection_branding/static/src/js/mail_unread_store_patch.js',
            'ncollection_branding/static/src/xml/error_dialogs_patch.xml',
            # Company > Appearance: the look of the bar and the system's colours, with their live preview.
            'ncollection_branding/static/src/appearance/appearance.scss',
            'ncollection_branding/static/src/appearance/look.js',
            'ncollection_branding/static/src/appearance/appearance.js',
            'ncollection_branding/static/src/appearance/appearance.xml',
            'ncollection_branding/static/src/stamp_designer/stamp_designer.scss',
            'ncollection_branding/static/src/stamp_designer/stamp_designer.js',
            'ncollection_branding/static/src/stamp_designer/stamp_designer.xml',
        ],
        # Odoo's dark colour scheme bundle: the SEMANTIC tokens reassigned, never a component rule (tokens.scss).
        'web.assets_web_dark': [
            ('before', 'ncollection_branding/static/src/scss/brand.variables.scss',
             'ncollection_branding/static/src/scss/brand.variables.dark.scss'),
            'ncollection_branding/static/src/scss/tokens.dark.scss',
        ],
        # Odoo loads the pivot and graph views from a bundle of its own.
        'web.assets_backend_lazy_dark': [
            ('before', 'ncollection_branding/static/src/scss/brand.variables.scss',
             'ncollection_branding/static/src/scss/brand.variables.dark.scss'),
        ],
        # Applications that are not a dependency: these bundles exist only where the application is installed.
        'point_of_sale._assets_pos': [
            'ncollection_branding/static/src/vendor/pos.xml',
        ],
        'point_of_sale.customer_display_assets': [
            'ncollection_branding/static/src/vendor/pos_logo.xml',
        ],
        'hr_attendance.assets_public_attendance': [
            'ncollection_branding/static/src/vendor/kiosk.xml',
        ],
        'web.assets_frontend': [
            'ncollection_branding/static/src/scss/tokens.scss',
            'ncollection_branding/static/src/scss/theme_colors.scss',
            'ncollection_branding/static/src/scss/fonts.scss',
            'ncollection_branding/static/src/scss/login.scss',
            'ncollection_branding/static/src/login/login_net.js',
            'ncollection_branding/static/src/login/user_choice.js',
            'ncollection_branding/static/src/login/user_choice.xml',
        ],
    },
    'images': ['static/description/icon.png'],
    'installable': True,
    'application': False,
    'auto_install': False,
}
