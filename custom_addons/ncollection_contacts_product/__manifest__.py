# pylint: disable=manifest-required-author
{
    'name': 'NCollection Contacts: Product',
    'version': '19.0.1.0.0',
    'category': 'Sales/CRM',
    'summary': 'The product a contact is interested in: on the contact, its lists, filters and the import template',
    'author': 'NCollection',
    'license': 'LGPL-3',
    # A bridge, so Contacts never pulls the product application into a tenant: it installs itself only where
    # both Contacts and Products already exist.
    'depends': ['ncollection_contacts', 'product'],
    'data': ['views/res_partner_views.xml'],
    'auto_install': True,
    'installable': True,
}
