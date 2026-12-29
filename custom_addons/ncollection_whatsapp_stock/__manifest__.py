# pylint: disable=manifest-required-author
{
    'name': 'NCollection WhatsApp Deliveries',
    'version': '19.0.1.0.0',
    'category': 'Marketing/WhatsApp',
    'summary': 'Tell the customer on WhatsApp that the delivery has left',
    'author': 'NCollection',
    'license': 'LGPL-3',
    'depends': ['ncollection_whatsapp', 'stock'],
    'data': ['views/stock_picking_type_views.xml'],
    'auto_install': True,
}
