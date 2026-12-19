# -*- coding: utf-8 -*-
"""19.0.1.6.0: PINT-AE 1.0.5 and the no-duplicate transport.

* Metal scrap has an official reverse-charge goods code since PINT-AE 1.0.5 (DL8.48.8.3): tax maps that carried the
  engine's own placeholder move to it. Issued documents are not touched: their payload and XML are archived as sent.
* A submission that was already tried before this version has no recorded send intent. It gets one, so its next run
  ASKS the ASP instead of sending: whether the earlier send arrived is exactly what is not known.
* Accepted documents enter the new poll schedule.

Idempotent: every statement only touches rows that still need it."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("UPDATE ncollection_einvoice_tax_map SET rcm_goods_type = 'DL8.48.8.3' "
               "WHERE rcm_goods_type = 'NC-METAL-SCRAP'")
    cr.execute("""
        INSERT INTO ncollection_einvoice_submission_send (submission_id, company_id, at, number, create_date,
        write_date) SELECT s.id, s.company_id, COALESCE(s.last_attempt_at, s.create_date), s.attempt_count,
               now() at time zone 'UTC', now() at time zone 'UTC'
          FROM ncollection_einvoice_submission s
         WHERE s.attempt_count > 0 AND s.state IN ('in_flight', 'retry_wait', 'attention', 'dead')
           AND NOT EXISTS (SELECT 1 FROM ncollection_einvoice_submission_send i WHERE i.submission_id = s.id)
    """)
    cr.execute("""
        UPDATE ncollection_einvoice_submission SET next_poll_at = now() at time zone 'UTC'
         WHERE state = 'done' AND asp_document_id IS NOT NULL AND next_poll_at IS NULL AND last_polled_at IS NULL
    """)
