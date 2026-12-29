# -*- coding: utf-8 -*-
"""Email Status of the last e-mail: the individual e-mails already sent to contacts, from Odoo's own notifications.
Nobody tracked their opening, so they are recorded as "sent" (``tracked`` false), never as "unread"; a bounce or a
refusal that is known stays known. Idempotent: one row per Message-ID and recipient."""


def migrate(cr, version):
    cr.execute("""
        INSERT INTO nc_email_track (email, message_id, sent_datetime, tracked, failed, create_date, write_date,
                                    create_uid, write_uid)
        SELECT DISTINCT ON (mm.message_id, r.email) r.email, mm.message_id, mm.date, FALSE,
               n.notification_status <> 'sent', now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC', 1, 1
          FROM mail_notification n
          JOIN mail_message mm ON mm.id = n.mail_message_id
          LEFT JOIN res_partner p ON p.id = n.res_partner_id
    CROSS JOIN LATERAL (SELECT coalesce(p.email_normalized, lower(trim(n.mail_email_address))) AS email) r
         WHERE n.notification_type = 'email' AND n.notification_status IN ('sent', 'bounce', 'exception')
           AND mm.message_type IN ('comment', 'email_outgoing') AND mm.model IN ('res.partner', 'mailing.contact')
           AND mm.message_id IS NOT NULL AND mm.date IS NOT NULL AND r.email LIKE '%@%'
           AND NOT EXISTS (SELECT 1 FROM nc_email_track k WHERE k.message_id = mm.message_id AND k.email = r.email)
      ORDER BY mm.message_id, r.email, (n.notification_status = 'sent') DESC""")
