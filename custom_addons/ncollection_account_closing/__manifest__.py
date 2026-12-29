# pylint: disable=manifest-required-author
{
    'name': 'NCollection Accounting Closing',
    'version': '19.0.1.0.0',
    'category': 'Accounting/Accounting',
    'summary': 'Deferred revenue and expenses, loans, lock dates, fiscal years, tax returns, working files, '
               'payment reminders',
    'author': 'NCollection',
    'license': 'LGPL-3',
    # What an accountant finds in Odoo and Community lacks. Every entry is an ordinary journal entry, every lock is
    # Odoo's own lock date, every figure is read from journal items: no second ledger. A companion of Accounting
    # (ncollection_subscription/models/companions.py): in no plan, never auto_install.
    'post_init_hook': 'post_init_hook',
    'depends': ['ncollection_account_core', 'ncollection_account_reports'],
    'data': [
        'security/ir.model.access.csv',
        'security/closing_rules.xml',
        'data/followup_mail.xml',
        'data/cron.xml',
        'views/deferral_views.xml',
        'views/loan_views.xml',
        'views/lock_dates_views.xml',
        'views/fiscal_year_views.xml',
        'views/tax_return_views.xml',
        'views/working_file_views.xml',
        'views/followup_views.xml',
        'views/report_views.xml',
    ],
}
