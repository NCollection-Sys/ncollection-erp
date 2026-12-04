# -*- coding: utf-8 -*-
"""QA-A (release twelve): audit rows carry their actor's id as plain data (``actor_uid``), so deleting a user no
longer makes that user's rows look altered. No digest is rewritten: see ``nc_backfill_actor``."""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.ncollection_account_audit.models.invoice_audit import nc_backfill_actor

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    for model in ('ncollection.invoice.audit', 'ncollection.invoice.header.audit'):
        Model = env[model].sudo()
        copied, recovered, unrecovered = nc_backfill_actor(
            cr, Model._table, lambda row_id, uid, M=Model: M.browse(row_id)._nc_digest_ok(actor_uid=uid))
        _logger.info("QA-A %s: actor id copied on %s row(s), recovered from the digest on %s, still unverifiable: %s",
                     model, copied, recovered, unrecovered)
