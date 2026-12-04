# -*- coding: utf-8 -*-
"""QA-A (release twelve): every audit event carries its actor as plain data (``nc_actor_uid`` + ``nc_actor_login``),
so deleting a user no longer makes that user's events verify as tampered.

Explicit, traceable, and no digest is ever rewritten:
1. events whose user still exists: ``nc_actor_uid = user_id`` (the digest material is unchanged by construction) and
   the login copied for display;
2. events whose user was ALREADY deleted and whose digest therefore fails: the original id is recovered only when
   exactly one former user id makes the STORED digest match again - the match itself proves the content. An event
   with no such id stays reported as untrusted, and its id is logged.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""UPDATE auditlog_log l SET nc_actor_uid = l.user_id, nc_actor_login = u.login
                    FROM res_users u WHERE u.id = l.user_id AND l.nc_actor_uid IS NULL""")
    copied = cr.rowcount
    cr.execute("SELECT id FROM auditlog_log WHERE nc_actor_uid IS NULL AND user_id IS NULL "
               "AND nc_content_hash IS NOT NULL")
    orphans = [r[0] for r in cr.fetchall()]
    recovered, unrecovered = 0, []
    if orphans:
        env = api.Environment(cr, SUPERUSER_ID, {})
        Log = env['auditlog.log'].sudo()
        cr.execute("SELECT last_value FROM res_users_id_seq")
        top = cr.fetchone()[0] or 0
        cr.execute("SELECT id FROM res_users")
        alive = {r[0] for r in cr.fetchall()}
        candidates = [uid for uid in range(1, top + 1) if uid not in alive]
        for log in Log.browse(orphans):
            if log.nc_content_hash == log._nc_row_digest(actor_uid=0):
                continue                    # written with no user: already verifies
            found = [uid for uid in candidates if log.nc_content_hash == log._nc_row_digest(actor_uid=uid)]
            if len(found) == 1:
                cr.execute("UPDATE auditlog_log SET nc_actor_uid = %s WHERE id = %s", (found[0], log.id))
                recovered += 1
            else:
                unrecovered.append(log.id)
    _logger.info("QA-A auditlog: actor copied on %s event(s), recovered from the digest on %s, still untrusted: %s",
                 copied, recovered, unrecovered)
