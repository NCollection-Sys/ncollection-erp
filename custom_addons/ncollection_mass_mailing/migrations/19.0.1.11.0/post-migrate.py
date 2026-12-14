# -*- coding: utf-8 -*-
"""Directive five, R09: recent campaign traces (last 90 days) are queued once, so the cron writes their history into
each recipient's chatter (idempotent: one message per trace and event). Older traces are left alone: a large tenant
would otherwise get one chatter message per historical event; they can be queued on purpose with
``UPDATE mailing_trace SET nc_activity_pending = TRUE WHERE ...`` if the owner wants a fuller history."""


def migrate(cr, version):
    cr.execute("""UPDATE mailing_trace SET nc_activity_pending = TRUE
                   WHERE NOT coalesce(is_test_trace, FALSE)
                     AND coalesce(sent_datetime, create_date) >= now() - interval '90 days'""")
