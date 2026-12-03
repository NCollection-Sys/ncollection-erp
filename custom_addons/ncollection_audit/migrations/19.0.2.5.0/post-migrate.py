# -*- coding: utf-8 -*-
"""R12 (release twelve): every recorded event gets its MASTER document (the document-centric list and history).

Master = the parent document when there is one (an invoice line -> its invoice), otherwise the document itself; and a
journal entry created by a payment (``account_move.origin_payment_id``) -> that payment. Only the two new metadata
columns are written: the event, its lines, date, author and tamper digest are untouched (the digest does not cover
them). Set-based SQL, idempotent (only rows without a master are filled), safe to re-run.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE auditlog_log
           SET nc_master_model = COALESCE(nc_parent_model, model_model),
               nc_master_res_id = COALESCE(NULLIF(nc_parent_res_id, 0), res_id)
         WHERE nc_master_model IS NULL AND res_id IS NOT NULL
    """)
    filled = cr.rowcount
    cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'account_move' "
               "AND column_name = 'origin_payment_id'")
    moved = 0
    if cr.fetchone():
        cr.execute("""
            UPDATE auditlog_log l
               SET nc_master_model = 'account.payment', nc_master_res_id = m.origin_payment_id
              FROM account_move m
             WHERE l.nc_master_model = 'account.move' AND l.nc_master_res_id = m.id
               AND m.origin_payment_id IS NOT NULL
        """)
        moved = cr.rowcount
    _logger.info("R12: %d audit events received their master document (%d re-homed to their payment)", filled, moved)
