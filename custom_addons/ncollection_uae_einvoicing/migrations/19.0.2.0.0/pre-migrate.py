# -*- coding: utf-8 -*-


def migrate(cr, version):
    """Two rules become partial indexes (models/connection.py, models/transport.py): one connection IN USE per company
    instead of one record, and one LIVING submission per document. The old constraints would keep refusing."""
    cr.execute("""
        ALTER TABLE ncollection_einvoice_provider
            DROP CONSTRAINT IF EXISTS ncollection_einvoice_provider_company_unique;
        ALTER TABLE ncollection_einvoice_submission
            DROP CONSTRAINT IF EXISTS ncollection_einvoice_submission_key_unique;
        DELETE FROM ir_model_constraint
         WHERE name IN ('ncollection_einvoice_provider_company_unique', 'ncollection_einvoice_submission_key_unique')
    """)
