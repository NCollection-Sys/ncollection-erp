# pylint: disable=manifest-required-author
# (proprietary NCollection module — same exemption the other ncollection_* modules carry.)
{
    'name': 'NCollection Email Marketing',
    'version': '19.0.1.17.0',
    'category': 'Marketing/Email Marketing',
    'summary': 'Campaign include / exclude, Import from Contacts, linked contact data, and the Email Marketing '
               'dashboard',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # Extends Odoo's own Email Marketing, never replaces it: the recipients of a mailing are still resolved by
    # mailing.mailing._get_recipients_domain (count, test, schedule and send alike) and sent by Odoo's composer
    # (blacklist, invalid emails, one copy per email, opt-outs). auto_install: every tenant with Email Marketing.
    'depends': ['mass_mailing', 'ncollection_contacts'],
    'data': [
        'security/ir.model.access.csv',
        'data/campaign_activity_cron.xml',
        'views/mailing_views.xml',
        'views/mailing_contact_company.xml',
        'views/dashboard_views.xml',
        'views/mailing_list_views.xml',
        'views/contact_workflow_views.xml',
        'views/email_settings_views.xml',
        'views/mail_compose_template_views.xml',
        'views/contact_mailing_lists_views.xml',
        'views/individual_email_layout.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_mass_mailing/static/src/dashboard/inbox_feed.js',
            'ncollection_mass_mailing/static/src/dashboard/inbox_feed.xml',
            'ncollection_mass_mailing/static/src/dashboard/dashboard.js',
            'ncollection_mass_mailing/static/src/dashboard/dashboard.xml',
            'ncollection_mass_mailing/static/src/dashboard/dashboard.scss',
            'ncollection_mass_mailing/static/src/select_dialog/select_dialog_search_panel.js',
            'ncollection_mass_mailing/static/src/contact/send_email.js',
            'ncollection_mass_mailing/static/src/contact/send_email.xml',
            'ncollection_mass_mailing/static/src/contact/open_activity_field.js',
            'ncollection_mass_mailing/static/src/contact/open_activity_field.xml',
            'ncollection_mass_mailing/static/src/contact/email_state_field.js',
            'ncollection_mass_mailing/static/src/contact/email_state_field.xml',
            'ncollection_mass_mailing/static/src/contact/mailing_contact_list.js',
            'ncollection_mass_mailing/static/src/contact/one_history.js',
            'ncollection_mass_mailing/static/src/contact/one_history.xml',
            'ncollection_mass_mailing/static/src/sent/*',
            'ncollection_mass_mailing/static/src/lists/list_band.scss',
        ],
        'web.assets_web_dark': [
            'ncollection_mass_mailing/static/src/dashboard/dashboard.dark.scss',
        ],
    },
    'auto_install': True,
}
