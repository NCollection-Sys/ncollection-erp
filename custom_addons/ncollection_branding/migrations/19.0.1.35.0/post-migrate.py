# -*- coding: utf-8 -*-
"""Company > Appearance: an empty "Buttons and links" colour now follows the accent colour.

Until this version an empty one showed the system's secondary colour. A company that left it empty keeps what it sees:
the colour it was shown is written down. The look itself needs nothing: every company starts on 'navy', the bar it has.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env['res.company'].with_context(active_test=False).search([('nc_secondary_color', 'in', [False, ''])])
    if companies:
        companies.write({'nc_secondary_color': env['ncollection.product.branding'].nc_brand()['secondary_color']})
