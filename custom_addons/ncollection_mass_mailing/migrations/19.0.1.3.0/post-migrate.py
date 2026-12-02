# -*- coding: utf-8 -*-
"""Requirement 09: fill Last Activity of existing mailing contacts from their real history (the newest message that
counts as activity), else their creation. Read-only on messages; writes only the four new columns."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        WITH last AS (
            SELECT DISTINCT ON (m.res_id) m.res_id, m.id, m.date, m.message_type, m.subject, m.mail_activity_type_id,
                   m.incoming_email_to, st.internal AS note
              FROM mail_message m
              LEFT JOIN mail_message_subtype st ON st.id = m.subtype_id
             WHERE m.model = 'mailing.contact'
               AND (m.message_type IN ('email', 'comment', 'email_outgoing') OR m.mail_activity_type_id IS NOT NULL)
             ORDER BY m.res_id, m.date DESC, m.id DESC
        )
        UPDATE mailing_contact c
           SET nc_last_activity_date = last.date,
               nc_last_message_id = last.id,
               nc_last_activity_type = CASE
                   WHEN last.mail_activity_type_id IS NOT NULL THEN 'activity'
                   WHEN last.message_type = 'email' THEN 'email_in'
                   WHEN last.note THEN 'note'
                   ELSE 'message' END,
               nc_last_activity_summary = LEFT(COALESCE(last.subject, ''), 120)
          FROM last
         WHERE last.res_id = c.id
    """)
    cr.execute("""
        UPDATE mailing_contact SET nc_last_activity_date = create_date, nc_last_activity_type = 'created',
               nc_last_activity_summary = 'Created'
         WHERE nc_last_activity_date IS NULL
    """)
    from odoo import SUPERUSER_ID, api
    env = api.Environment(cr, SUPERUSER_ID, {})
    langs = [code for code, _name in env['res.lang'].get_installed() if code != 'en_US']
    if langs:
        env['ir.module.module']._load_module_terms(['ncollection_mass_mailing'], langs, overwrite=False)
