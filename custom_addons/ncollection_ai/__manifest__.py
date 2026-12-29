# -*- coding: utf-8 -*-
# Full module documentation lives in README.rst and in each model's docstring.
# `description` is deprecated (pylint-odoo C8103) and the superfluous keys
# `data`/`installable`/`application` are omitted deliberately: they equal the
# Odoo defaults, and the last two new-module PRs in this repo (#101, #119) each
# added exactly +1 pylint finding by following this pattern.
{
    'name': 'AI',
    'summary': 'The assistant: agents and tools that work with the rights of '
               'the person asking, changes only after a confirmation card',
    'version': '19.0.2.2.0',
    'category': 'Productivity',
    'author': 'NCollection',
    'license': 'LGPL-3',
    # Sold on its own (ncollection_core NATIVE_SOLD_APPS): offered in the plan and tenant pickers; no Home tile.
    'application': True,
    # ncollection_core carries the P4-T01 aggregation engine this consumes.
    # html_editor: its AI requests are answered by our gateway instead of Odoo's service.
    'depends': ['ncollection_core', 'html_editor'],
    'data': [
        'security/ir.model.access.csv',
        'security/chat_security.xml',
        'data/chat_retention.xml',
        'data/agents.xml',
        'views/readiness_views.xml',
        'views/agent_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'ncollection_ai/static/src/assistant/*',
            'ncollection_ai/static/src/editor/*',
        ],
    },
}
