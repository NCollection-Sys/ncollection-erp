# -*- coding: utf-8 -*-
# pylint: disable=manifest-required-author
# (proprietary NCollection module — same exemption the other ncollection_* modules carry.)
{
    'name': 'WhatsApp',
    'version': '19.0.1.0.0',
    'category': 'Marketing/WhatsApp',
    'summary': 'Send approved WhatsApp messages from any document and answer customers from Discuss',
    'author': 'NCollection',
    'license': 'LGPL-3',
    # Our own code, on Meta's official Cloud API and Odoo Community's mail module. Nothing of Odoo Enterprise is
    # used. Sold on its own (ncollection_core NATIVE_SOLD_APPS). docs/markdown/WHATSAPP.md
    'depends': ['mail', 'phone_validation', 'portal', 'ncollection_core', 'ncollection_contacts'],
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        'security/rules.xml',
        'data/cron.xml',
        'views/account_views.xml',
        'views/template_views.xml',
        'views/interactive_views.xml',
        'views/message_views.xml',
        'views/blocklist_views.xml',
        'views/ir_actions_server_views.xml',
        'views/res_partner_views.xml',
        'wizard/wizard_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_whatsapp/static/src/**/*',
        ],
    },
    'application': True,        # never auto_install: it exists in a workspace only when its plan names it
}
