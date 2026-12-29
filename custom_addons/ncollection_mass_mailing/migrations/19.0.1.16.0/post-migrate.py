# -*- coding: utf-8 -*-
"""Last Activity now also reads the Contact's own history: recompute the mailing contacts whose Contact has one."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""
        SELECT DISTINCT c.id FROM mailing_contact c
          JOIN mail_message m ON m.model = 'res.partner' AND m.res_id = c.partner_id
         WHERE m.message_type IN ('email', 'comment', 'email_outgoing') OR m.mail_activity_type_id IS NOT NULL
            OR m.nc_trace_id IS NOT NULL ORDER BY c.id""")
    ids = [row[0] for row in cr.fetchall()]
    for start in range(0, len(ids), 500):
        env['mailing.contact'].browse(ids[start:start + 500])._nc_recompute_last_activity()
        env.invalidate_all()
