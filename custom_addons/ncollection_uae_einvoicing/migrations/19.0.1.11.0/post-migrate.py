# -*- coding: utf-8 -*-


def migrate(cr, version):
    """Status reads now go on until day 90. A document whose reads had ended before gets the later ones too."""
    cr.execute("""
        UPDATE ncollection_einvoice_submission s SET next_poll_at = now() AT TIME ZONE 'UTC'
          FROM ncollection_einvoice e
         WHERE e.id = s.einvoice_id AND s.state = 'done' AND s.next_poll_at IS NULL
           AND e.superseded_by_id IS NULL AND e.fta_state IN ('pending', 'tdd_available')
           AND s.last_attempt_at > now() AT TIME ZONE 'UTC' - interval '90 days'""")
