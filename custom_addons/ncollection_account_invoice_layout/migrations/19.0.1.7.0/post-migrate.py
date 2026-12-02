# -*- coding: utf-8 -*-
"""Load this module's NEW Arabic terms (requirements after cc4d89f0) without overwriting any existing one."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if langs:
        env['ir.module.module']._load_module_terms(['ncollection_account_invoice_layout'], langs, overwrite=False)
