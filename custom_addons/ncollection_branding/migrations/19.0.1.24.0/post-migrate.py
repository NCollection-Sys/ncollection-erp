# -*- coding: utf-8 -*-
"""Load this module's NEW Arabic terms (requirements after 56b1422e) on a database that already has the module.

Without overwrite: only terms that have no translation yet are written, so nothing a workspace already shows changes.
Through Odoo's own loader, this module only. Idempotent.
"""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    _untouched_bilingual_to_single(cr)
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if langs:
        env['ir.module.module']._load_module_terms(['ncollection_branding'], langs, overwrite=False)


def _untouched_bilingual_to_single(cr):
    """Requirement 06 made "Bilingual" REAL. It was the shipped default and printed nothing different, and module
    data loads touch these rows, so an edited row cannot be told from an untouched one. Every template goes to the new
    default (document language only): the printed output stays exactly what it was, and bilingual becomes an explicit
    choice (Print Template or one document's Print Settings)."""
    cr.execute("UPDATE ncollection_document_type SET nc_language_mode = 'single' WHERE nc_language_mode = 'bilingual'")
