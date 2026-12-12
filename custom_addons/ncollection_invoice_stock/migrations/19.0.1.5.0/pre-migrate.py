"""Directive four, requirement 3: the single direct-invoice stock mode becomes two independent settings (customer
invoices = outgoing, vendor bills = incoming). Every existing company keeps EXACTLY its behaviour: both new columns
take the company's current mode before the ORM creates them (so the ORM default never applies to an existing row).
The old column ``nc_invoice_stock_mode`` is left in place, untouched, as the record of the pre-upgrade value
(reversible: a downgrade reads it back; the field itself is now a computed summary)."""
import logging

from psycopg2 import sql

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'res_company' "
               "AND column_name = 'nc_invoice_stock_mode'")
    if not cr.fetchone():
        return
    # the old column becomes the record of the pre-upgrade value; its field is now computed, so new companies must
    # not need a value in it
    cr.execute("ALTER TABLE res_company ALTER COLUMN nc_invoice_stock_mode DROP NOT NULL")
    for column in ('nc_invoice_stock_out_mode', 'nc_invoice_stock_in_mode'):
        ident = sql.Identifier(column)
        cr.execute(sql.SQL("ALTER TABLE res_company ADD COLUMN IF NOT EXISTS {} varchar").format(ident))
        cr.execute(sql.SQL("UPDATE res_company SET {col} = COALESCE(nc_invoice_stock_mode, 'off') WHERE {col} IS NULL")
                   .format(col=ident))
        _logger.info('directive four: %s copied from nc_invoice_stock_mode for %s companies', column, cr.rowcount)
