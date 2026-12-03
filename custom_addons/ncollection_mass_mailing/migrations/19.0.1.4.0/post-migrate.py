# -*- coding: utf-8 -*-
"""Recompute every mailing contact's Last Activity from its chatter with the corrected rules (the 19.0.1.3.0
backfill used the subject, which the composer pre-fills with the contact's name, and missed e-mails whose
recipients are linked after the message row). Idempotent: unchanged contacts are not written; batched; resumable
(running it again only fixes what is still wrong). Messages are only read."""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)
BATCH = 1000


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if langs:
        env['ir.module.module']._load_module_terms(['ncollection_mass_mailing'], langs, overwrite=False)
    Contact = env['mailing.contact'].with_context(active_test=False)
    ids = Contact.search([], order='id').ids
    changed = 0
    for start in range(0, len(ids), BATCH):
        changed += Contact.browse(ids[start:start + BATCH])._nc_recompute_last_activity()
        env.invalidate_all()
    _logger.info("Last Activity backfill: %s contacts checked, %s corrected", len(ids), changed)
