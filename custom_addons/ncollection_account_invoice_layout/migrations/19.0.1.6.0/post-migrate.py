# -*- coding: utf-8 -*-
"""Load this module's NEW Arabic terms (requirements after 56b1422e) on a database that already has the module.

Without overwrite: only terms that have no translation yet are written, so nothing a workspace already shows changes.
Through Odoo's own loader, this module only. Idempotent.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if langs:
        env['ir.module.module']._load_module_terms(['ncollection_account_invoice_layout'], langs, overwrite=False)
