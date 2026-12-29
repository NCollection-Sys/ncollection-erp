# -*- coding: utf-8 -*-
"""REQ-006: quotation / sales order lines get the invoice pricing tools (nc.order.line.pricing.mixin, ncollection_core)
and hand each invoice its exact share of a money discount."""
from odoo import api, fields, models
from odoo.tools import SQL
from odoo.addons.ncollection_core.models.order_line_pricing import pricing_fields


class SaleOrderLine(models.Model):
    _inherit = ['sale.order.line', 'nc.order.line.pricing.mixin']
    _name = 'sale.order.line'
    locals().update(pricing_fields())

    # ---- closing a period: delivered or received and not on an invoice yet, or the other way round
    nc_accrual = fields.Selection(
        [('to_invoice', 'Delivered, not invoiced'), ('ahead', 'Invoiced, not delivered')], string='Not in Balance',
        compute='_compute_nc_accrual', search='_search_nc_accrual')
    nc_accrual_amount = fields.Monetary(string='Amount Not in Balance', compute='_compute_nc_accrual',
                                        currency_field='currency_id')

    @api.depends('qty_delivered', 'qty_invoiced', 'price_subtotal', 'product_uom_qty')
    def _compute_nc_accrual(self):
        for line in self:
            left = line.qty_delivered - line.qty_invoiced
            line.nc_accrual = 'to_invoice' if left > 0 else 'ahead' if left < 0 else False
            line.nc_accrual_amount = abs(left) * line.price_subtotal / line.product_uom_qty \
                if line.product_uom_qty else 0.0

    @api.model
    def _search_nc_accrual(self, operator, value):
        """Compares two stored columns, which a domain cannot do; the record rules still decide what is seen."""
        if operator != 'in':
            return NotImplemented
        signs = [sign for key, sign in (('to_invoice', '>'), ('ahead', '<')) if key in value]
        if not signs:
            return [(0, '=', 1)]
        self.flush_model(['qty_delivered', 'qty_invoiced', 'display_type'])
        test = SQL(' OR ').join(
            SQL("round((COALESCE(l.qty_delivered, 0) - COALESCE(l.qty_invoiced, 0))::numeric, 6) %s 0", SQL(sign))
            for sign in signs)
        return [('id', 'in', SQL("(SELECT l.id FROM sale_order_line l WHERE l.display_type IS NULL AND (%s))", test))]

    def _nc_qty(self):
        return self.product_uom_qty

    def _nc_qty_field(self):
        return 'product_uom_qty'

    def _nc_is_product_line(self):
        self.ensure_one()
        return not self.display_type and not self.is_downpayment and not self._is_global_discount()

    @api.depends('nc_discount_mode', 'nc_discount_fixed', 'discount', 'price_unit', 'currency_id', 'product_uom_qty')
    def _compute_nc_discount_amount(self):
        return super()._compute_nc_discount_amount()

    def _prepare_base_line_for_taxes_computation(self, **kwargs):
        return self._nc_base_line_exact(super()._prepare_base_line_for_taxes_computation(**kwargs))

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
        if {'product_uom_qty', 'price_unit', 'nc_discount_fixed', 'nc_discount_mode'} & set(vals):
            self._nc_rederive_discount()
        return result

    def _prepare_invoice_line(self, **optional_values):
        res = super()._prepare_invoice_line(**optional_values)
        if res.get('display_type', 'product') != 'product':
            return res
        share = self._nc_invoice_discount_share(self.qty_to_invoice, self.invoice_lines)
        if share is not None:
            res.update(self._nc_share_vals(share, self.qty_to_invoice, self.price_unit))
        return res

    @api.constrains('product_uom_qty')
    def _check_nc_discount_fixed_quantity(self):
        self._check_nc_discount_fixed()

    def _compute_discount(self):
        """Odoo recomputes Disc.% from the pricelist whenever the quantity changes; a money discount the user typed
        stays, and Disc.% keeps following it."""
        fixed = self.filtered(lambda line: line.nc_discount_mode == 'amount' and line._nc_is_product_line())
        result = super(SaleOrderLine, self - fixed)._compute_discount()
        for line in fixed:
            line.discount = line._nc_exact_percent()
        return result

    def _get_gross_price_unit(self):
        """Accruals at a date: the exact discount, not its 2-decimal percentage."""
        price = super()._get_gross_price_unit()
        stored = 1 - self.discount / 100.0
        if self.nc_discount_mode == 'amount' and self._nc_is_product_line() and stored:
            price *= (1 - self._nc_exact_percent() / 100.0) / stored
        return price
