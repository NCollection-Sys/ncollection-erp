# -*- coding: utf-8 -*-
"""Noto Kufi Arabic in Odoo's own report layouts: the stylesheet Odoo generated from ``web.styles_company_report`` is
a stored file, written again only when a company changes its layout. Writing it here is idempotent.

An END script, and with the template cache dropped first, on purpose: the upgrade renders and caches that template
before this module's own view is applied to it, and the file would be written without the font (measured)."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'load_all_views': True})
    env.registry.clear_cache('templates')
    env['res.company']._update_asset_style()
