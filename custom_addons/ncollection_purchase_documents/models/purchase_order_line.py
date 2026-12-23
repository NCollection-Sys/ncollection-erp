# -*- coding: utf-8 -*-
"""REQ-006: RFQ / purchase order lines get the invoice pricing tools (nc.order.line.pricing.mixin, ncollection_core)
and hand each vendor bill its exact share of a money discount (converted like the unit price)."""
from odoo import api, fields, models
from odoo.addons.ncollection_core.models.order_line_pricing import pricing_fields


class PurchaseOrderLine(models.Model):
    _inherit = ['purchase.order.line', 'nc.order.line.pricing.mixin']
    _name = 'purchase.order.line'
    locals().update(pricing_fields())

    def _nc_qty(self):
        return self.product_qty

    def _nc_qty_field(self):
        return 'product_qty'

    @api.depends('nc_discount_mode', 'nc_discount_fixed', 'discount', 'price_unit', 'currency_id', 'product_qty')
    def _compute_nc_discount_amount(self):
        return super()._compute_nc_discount_amount()

    def _prepare_base_line_for_taxes_computation(self):
        return self._nc_base_line_exact(super()._prepare_base_line_for_taxes_computation())

    @api.depends('nc_discount_mode', 'nc_discount_fixed')
    def _compute_amount(self):
        return super()._compute_amount()

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self.browse()._nc_pricing_prepare_vals(vals) for vals in vals_list]
        lines = super().create(vals_list)
        lines._nc_rederive_discount()
        return lines

    def write(self, vals):
        result = super().write(self._nc_pricing_prepare_vals(vals))
        if {'product_qty', 'price_unit', 'nc_discount_fixed', 'nc_discount_mode'} & set(vals):
            self._nc_rederive_discount()
        return result

    def _prepare_account_move_line(self, move=False):
        res = super()._prepare_account_move_line(move)
        if res.get('display_type', 'product') != 'product':
            return res
        # signed: a return has a negative quantity to bill, which Odoo turns positive on a vendor refund
        sign = -1.0 if move and move.move_type == 'in_refund' else 1.0
        share = self._nc_invoice_discount_share(sign * (res.get('quantity') or 0.0), self.invoice_lines)
        if share is None:
            return res
        bill_currency = move and move.currency_id or self.currency_id
        date = move and (move.invoice_date or move.date) or fields.Date.today()
        share = sign * self.currency_id._convert(share, bill_currency, self.company_id, date)
        res.update(self._nc_share_vals(share, res.get('quantity') or 0.0, res.get('price_unit', 0.0)))
        return res

    @api.constrains('product_qty')
    def _check_nc_discount_fixed_quantity(self):
        self._check_nc_discount_fixed()

    def _nc_fixed_lines(self):
        return self.filtered(lambda line: line.nc_discount_mode == 'amount' and line._nc_is_product_line())

    def _compute_price_unit_and_date_planned_and_name(self):
        """Odoo resets Disc.% to the vendor's when the quantity changes; a money discount the user typed stays."""
        fixed = self._nc_fixed_lines()
        result = super()._compute_price_unit_and_date_planned_and_name()
        for line in fixed:
            line.discount = line._nc_exact_percent()
        return result

    @api.depends('nc_discount_mode', 'nc_discount_fixed', 'product_qty')
    def _compute_price_unit_discounted(self):
        """Receipts are valued at this price: exact, not through the 2-decimal Disc.%."""
        result = super()._compute_price_unit_discounted()
        for line in self._nc_fixed_lines():
            line.price_unit_discounted = line.price_unit * (1 - line._nc_exact_percent() / 100.0)
        return result

    def _get_gross_price_unit(self):
        """Accruals at a date: the exact discount, not its 2-decimal percentage."""
        price = super()._get_gross_price_unit()
        stored = 1 - self.discount / 100.0
        if self.nc_discount_mode == 'amount' and self._nc_is_product_line() and stored:
            price *= (1 - self._nc_exact_percent() / 100.0) / stored
        return price
