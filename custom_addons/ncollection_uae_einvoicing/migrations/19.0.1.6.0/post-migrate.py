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
    # ... and says so. The earlier version called eight unanswered sends "failed": whether the ASP holds the document
    # is not known, so it waits for an administrator instead of being offered for correction (a second fiscal document)
    cr.execute("""
        UPDATE ncollection_einvoice_submission s SET outcome_unknown = true,
               state = CASE WHEN s.state = 'dead' THEN 'attention' ELSE s.state END
         WHERE s.state IN ('in_flight', 'retry_wait', 'attention', 'dead')
           AND EXISTS (SELECT 1 FROM ncollection_einvoice_submission_send i
                        WHERE i.submission_id = s.id AND i.cleared_at IS NULL)
    """)
    cr.execute("""
        WITH moved AS (
            UPDATE ncollection_einvoice e SET submission_state = 'transient_failure'
              FROM ncollection_einvoice_submission s
             WHERE s.einvoice_id = e.id AND s.revision = e.revision AND s.state = 'attention' AND s.outcome_unknown
               AND e.submission_state = 'permanent_failure'
            RETURNING e.id)
        INSERT INTO ncollection_einvoice_history (einvoice_id, at, actor_id, dimension, from_state, to_state, event,
               detail, create_date, write_date)
        SELECT id, now() at time zone 'UTC', 1, 'submission_state', 'permanent_failure', 'transient_failure',
               'migrated', 'whether the ASP stored this document was never established; it is asked on restart',
               now() at time zone 'UTC', now() at time zone 'UTC' FROM moved
    """)
    cr.execute("""
        UPDATE ncollection_einvoice_submission SET next_poll_at = now() at time zone 'UTC'
         WHERE state = 'done' AND asp_document_id IS NOT NULL AND next_poll_at IS NULL
    """)
    # the earlier A-Cube adapter said "reported to the FTA" as soon as the tax data document could be downloaded. The
    # event stays as it was received; the claim it led to is corrected
    cr.execute("""
        WITH claimed AS (
            SELECT DISTINCT ON (ev.einvoice_id) ev.einvoice_id, e.fta_reference
              FROM ncollection_einvoice_event ev JOIN ncollection_einvoice e ON e.id = ev.einvoice_id
             WHERE ev.kind = 'fta' AND ev.status = 'reported' AND ev.message_id LIKE 'acube:%:tdd:%'
               AND e.fta_state = 'reported'
        ), fixed AS (
            UPDATE ncollection_einvoice e SET fta_state = 'tdd_available', fta_reference = NULL,
                   tdd_reference = COALESCE(e.tdd_reference, c.fta_reference)
              FROM claimed c WHERE c.einvoice_id = e.id RETURNING e.id)
        INSERT INTO ncollection_einvoice_history (einvoice_id, at, actor_id, dimension, from_state, to_state, event,
               detail, create_date, write_date)
        SELECT id, now() at time zone 'UTC', 1, 'fta_state', 'reported', 'tdd_available', 'migrated',
               'the tax data document was available; no confirmation by the FTA was ever received',
               now() at time zone 'UTC', now() at time zone 'UTC' FROM fixed
    """)
    # which provider and environment each submission went to
    cr.execute("""
        UPDATE ncollection_einvoice_submission s SET environment = p.adapter
          FROM ncollection_einvoice_provider p WHERE p.id = s.provider_id AND s.environment IS NULL
    """)
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'ncollection_einvoice_provider' AND column_name = 'nc_acube_environment'
    """)
    if cr.fetchone():
        cr.execute("""
            UPDATE ncollection_einvoice_submission s SET environment = 'acube:' || p.nc_acube_environment
              FROM ncollection_einvoice_provider p WHERE p.id = s.provider_id AND s.environment = 'acube'
        """)
    # ... and where the documents already received came from: the environment of such a provider is fixed
    cr.execute("""
        UPDATE ncollection_einvoice_provider p SET nc_inbound_environment = p.adapter
         WHERE p.adapter IS NOT NULL AND p.nc_inbound_environment IS NULL
           AND EXISTS (SELECT 1 FROM ncollection_einvoice_inbound i WHERE i.provider_id = p.id)
    """)
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'ncollection_einvoice_provider' AND column_name = 'nc_acube_environment'
    """)
    if cr.fetchone():
        cr.execute("""
            UPDATE ncollection_einvoice_provider SET nc_inbound_environment = 'acube:' || nc_acube_environment
             WHERE nc_inbound_environment = 'acube' AND nc_acube_environment IS NOT NULL
        """)
