# -*- coding: utf-8 -*-
"""Columns of the invoice lines that are off by default stay off for a company that had already arranged its columns.

The view says so for whoever never arranged them. A saved arrangement lists the HIDDEN columns, so an older one, which
never mentioned these, would show them: Image (off by default since this version, owner 2026-12-29) and the two
deferral dates (new in this release). Each is added once; anyone can tick it again afterwards. A row whose
column_hidden is NULL saved only the order: the view decides there, and it is left alone.
"""

COLUMNS = ('nc_product_image', 'nc_deferred_start_date', 'nc_deferred_end_date')


def migrate(cr, version):
    if not version:
        return
    for name in COLUMNS:
        cr.execute("""
            UPDATE ncollection_invoice_column_pref
               SET column_hidden = CONCAT_WS(',', NULLIF(column_hidden, ''), %(name)s)
             WHERE list_key = 'invoice_lines'
               AND column_hidden IS NOT NULL
               AND NOT (%(name)s = ANY(string_to_array(column_hidden, ',')))
        """, {'name': name})
