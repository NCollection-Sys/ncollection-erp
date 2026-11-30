# -*- coding: utf-8 -*-
"""Requirement 15: events recorded before this version get their document's description and partner.

The snapshot did not exist then, so the document's CURRENT description is the best evidence available (a deleted
document has none: left empty). Only the two new snapshot columns are filled - the event itself, its lines, its date,
author and tamper digest are untouched (the digest does not cover these columns). Batched per document, idempotent
(only empty snapshots are filled).
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    Log = env['auditlog.log'].sudo()
    cr.execute("""
        SELECT model_id, res_id, array_agg(id) FROM auditlog_log
         WHERE nc_doc_description IS NULL AND res_id IS NOT NULL AND model_id IS NOT NULL
         GROUP BY model_id, res_id
    """)
    filled = 0
    for model_id, res_id, ids in cr.fetchall():
        description, partner = Log._nc_snapshot_of(model_id, res_id)
        if description or partner:
            cr.execute("UPDATE auditlog_log SET nc_doc_description = %s, nc_partner_name = %s WHERE id = ANY(%s)",
                       (description or None, partner or None, ids))
            filled += len(ids)
    _logger.info("Requirement 15: %d audit events received their document's description", filled)
