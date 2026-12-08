# pylint: disable=manifest-required-author
# (C8101 wants the OCA as author; this is a proprietary NCollection module.)
{
    'name': 'NCollection Mail Workspace',
    'version': '19.0.1.1.0',
    'summary': 'Inbox, folders, threads, multi-mailbox and individual e-mail with the campaign template gallery, '
               'inside Email Marketing. Uses the existing incoming (IMAP) and outgoing (SMTP) mail servers.',
    'category': 'Marketing/Email Marketing',
    'license': 'LGPL-3',
    'author': 'NCollection',
    'depends': ['mass_mailing', 'ncollection_core', 'ncollection_mass_mailing'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/cron.xml',
        'views/mailbox_views.xml',
        'views/message_views.xml',
        'views/contact_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_mail_workspace/static/src/workspace/*',
            'ncollection_mail_workspace/static/src/dashboard_inbox/*',
        ],
    },
    'auto_install': ['mass_mailing'],
}
