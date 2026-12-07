from odoo import fields, models, tools


class InvoiceStockHistory(models.Model):
    """Read-only: posted direct invoices / bills with storable products and no
    stock movement. A report for review; nothing is ever reconstructed."""
    _name = 'ncollection.invoice.stock.history'
    _description = 'Direct invoices without stock movement (history)'
    _auto = False
    _order = 'date desc, id desc'

    move_id = fields.Many2one('account.move', readonly=True)
    line_id = fields.Many2one('account.move.line', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    move_type = fields.Selection([
        ('out_invoice', 'Customer Invoice'), ('out_refund', 'Customer Credit Note'),
        ('in_invoice', 'Vendor Bill'), ('in_refund', 'Vendor Refund')], readonly=True)
    date = fields.Date(readonly=True)
    partner_id = fields.Many2one('res.partner', readonly=True)
    product_id = fields.Many2one('product.product', readonly=True)
    quantity = fields.Float(readonly=True)
    amount = fields.Float('Untaxed amount', readonly=True)

    def _nc_order_link_sql(self):
        clauses = []
        cr = self.env.cr
        cr.execute("SELECT to_regclass('sale_order_line_invoice_rel'), "
                   "EXISTS(SELECT 1 FROM information_schema.columns WHERE table_name='account_move_line' "
                   "AND column_name='purchase_line_id')")
        sale_rel, has_po = cr.fetchone()
        if sale_rel:
            clauses.append('NOT EXISTS (SELECT 1 FROM sale_order_line_invoice_rel r WHERE r.invoice_line_id = l.id)')
        if has_po:
            clauses.append('l.purchase_line_id IS NULL')
        return ''.join(' AND ' + c for c in clauses)

    def _register_hook(self):
        # Rebuilt on every registry load: installing Sales or Purchase later is
        # reflected without upgrading this module.
        super()._register_hook()
        self.init()

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute(f"""
            CREATE VIEW {self._table} AS
            SELECT l.id, l.id AS line_id, m.id AS move_id, m.company_id, m.move_type, m.date,
                   m.partner_id, l.product_id, l.quantity, l.price_subtotal AS amount
              FROM account_move_line l
              JOIN account_move m ON m.id = l.move_id
              JOIN product_product pp ON pp.id = l.product_id
              JOIN product_template pt ON pt.id = pp.product_tmpl_id
             WHERE m.state = 'posted'
               AND m.move_type IN ('out_invoice', 'out_refund', 'in_invoice', 'in_refund')
               AND l.display_type = 'product'
               AND pt.is_storable
               AND NOT EXISTS (SELECT 1 FROM stock_move sm
                                WHERE sm.nc_invoice_line_id = l.id AND sm.state != 'cancel')
               {self._nc_order_link_sql()}
        """)
