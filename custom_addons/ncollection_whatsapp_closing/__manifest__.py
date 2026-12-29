# pylint: disable=manifest-required-author
{
    'name': 'NCollection WhatsApp Payment Reminders',
    'version': '19.0.1.0.0',
    'category': 'Marketing/WhatsApp',
    'summary': 'Payment reminders on WhatsApp, per reminder level',
    'author': 'NCollection',
    'license': 'LGPL-3',
    'depends': ['ncollection_whatsapp', 'ncollection_account_closing'],
    'data': ['views/followup_level_views.xml'],
    'auto_install': True,
}
