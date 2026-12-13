# -*- coding: utf-8 -*-
"""Directive five, R09: existing campaign traces are queued once, so the cron writes their history into each
recipient's chatter (idempotent: one message per trace and event)."""


def migrate(cr, version):
    cr.execute("UPDATE mailing_trace SET nc_activity_pending = TRUE WHERE NOT coalesce(is_test_trace, FALSE)")
