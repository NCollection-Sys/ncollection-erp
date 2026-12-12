from odoo import fields, models

# Marks the validation made by the posting of an invoice. An object, compared by identity: a client can put any
# JSON value in a context over RPC, never this one, so a manual validation cannot be logged as automatic.
AUTOMATIC = object()


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    nc_invoice_id = fields.Many2one(
        'account.move', string='Source invoice / bill', index='btree_not_null',
        readonly=True, copy=True, check_company=True)

    def _action_done(self):
        res = super()._action_done()
        # audit (directive four, 4.8): every validated operation of a direct invoice / bill,
        # automatic or by the warehouse
        Event = self.env['ncollection.invoice.stock.event']
        for picking in self.filtered(lambda p: p.nc_invoice_id and p.state == 'done'):
            # the invoice is read as a system record: a storekeeper validating has no accounting rights
            Event._nc_log(picking.nc_invoice_id.sudo(), 'validated', picking,
                          automatic=self.env.context.get('nc_stock_automatic') is AUTOMATIC)
        return res


class StockMove(models.Model):
    _inherit = 'stock.move'

    nc_invoice_line_id = fields.Many2one(
        'account.move.line', string='Source invoice line', index='btree_not_null',
        readonly=True, copy=True)

    def _get_value_from_account_move(self, quantity, at_date=None):
        """A receipt from a direct vendor bill is valued at the bill price,
        the way purchase_stock values a receipt from its purchase order's bill."""
        data = super()._get_value_from_account_move(quantity, at_date=at_date)
        aml = self.nc_invoice_line_id
        if not aml or data.get('quantity') or aml.move_id.state != 'posted':
            return data
        if aml.move_id.move_type != 'in_invoice' or not aml.quantity:
            return data
        if at_date and aml.date > fields.Date.to_date(at_date):
            return data
        bill_qty = aml.product_uom_id._compute_quantity(aml.quantity, self.product_id.uom_id)
        if not bill_qty:
            return data
        value = aml.company_id.currency_id.round(aml.price_subtotal / (aml.currency_rate or 1.0))
        qty = min(quantity, bill_qty)
        data.update({
            'quantity': qty,
            'value': value * qty / bill_qty,
            'description': self.env._('%(value)s for %(quantity)s %(unit)s from %(bill)s',
                                      value=self.company_currency_id.format(value * qty / bill_qty), quantity=qty,
                                      unit=self.product_id.uom_id.name, bill=aml.move_id.display_name),
        })
        return data


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def action_nc_view_stock_moves(self):
        action = self.env['ir.actions.act_window']._for_xml_id('stock.stock_move_action')
        action['domain'] = [('product_id', 'in', self.ids)]
        # every move of the product - done AND pending (a prepared receipt not yet validated must be visible) - as a
        # list first, newest first; the Done filter stays one click away in the search panel
        action['context'] = {'create': False}
        views = action.get('views') or []
        action['views'] = sorted(views, key=lambda v: v[1] != 'list')
        action['view_mode'] = ','.join(v[1] for v in action['views'])
        return action


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def action_nc_view_stock_moves(self):
        return self.product_variant_ids.action_nc_view_stock_moves()
