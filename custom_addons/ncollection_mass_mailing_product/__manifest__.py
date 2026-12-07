# pylint: disable=manifest-required-author
{
    'name': 'NCollection Email Marketing: Product',
    'version': '19.0.1.0.0',
    'category': 'Marketing/Email Marketing',
    'summary': "The contact's Product on Mailing Contacts (one value with the contact)",
    'author': 'NCollection',
    'license': 'LGPL-3',
    'depends': ['ncollection_contacts_product', 'ncollection_mass_mailing'],
    'data': ['views/mailing_contact_views.xml'],
    'auto_install': True,
    'installable': True,
}
