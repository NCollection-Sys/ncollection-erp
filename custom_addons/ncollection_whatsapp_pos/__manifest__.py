# pylint: disable=manifest-required-author
{
    'name': 'NCollection WhatsApp Shop Receipts',
    'version': '19.0.1.0.0',
    'category': 'Marketing/WhatsApp',
    'summary': 'Send the shop receipt on WhatsApp',
    'author': 'NCollection',
    'license': 'LGPL-3',
    'depends': ['ncollection_whatsapp', 'point_of_sale'],
    'data': ['views/pos_config_views.xml'],
    'assets': {
        'point_of_sale._assets_pos': ['ncollection_whatsapp_pos/static/src/**/*'],
    },
    'auto_install': True,
}
