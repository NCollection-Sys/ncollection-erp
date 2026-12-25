# pylint: disable=manifest-required-author
# (C8101 wants the OCA as author; this is a proprietary NCollection module.)
{
    'name': 'NCollection UAE E-Invoicing: DocFlow adapter',
    'version': '19.0.0.1.0',
    'category': 'Accounting/Localizations',
    'summary': 'ASP adapter for DocFlow, built from its public API reference only. Never run against a DocFlow '
    'environment (no account yet): for sandbox trials, not for production.',
    'author': 'NCollection',
    'website': 'https://ncollection.com',
    'license': 'LGPL-3',
    # optional, like every adapter: installed where a company uses this provider. The engine never imports it.
    # NO pip dependency: `requests` and `lxml` are in the Odoo image.
    'depends': ['ncollection_uae_einvoicing'],
    'data': [
        'views/provider_views.xml',
    ],
}
