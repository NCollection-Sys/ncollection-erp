# -*- coding: utf-8 -*-
"""N07: invoices print in the language of the person printing.

'partner' was the field DEFAULT, not a choice anyone made on screen (the column has no history), so every Print
Template still on it moves to the new default 'user'. A fixed language ('en_US', 'ar_001', ...) or 'company' is an
explicit choice and is kept. Labels 'single' and direction 'auto' were already the defaults. Per-document Print
Settings ('default' = follow the template) are untouched.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("UPDATE ncollection_document_type SET nc_print_lang = 'user' WHERE nc_print_lang = 'partner'")
    _logger.info("N07: %s print template(s) now print in the printing user's language", cr.rowcount)
