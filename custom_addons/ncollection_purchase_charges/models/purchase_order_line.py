# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.addons.ncollection_account_invoice_layout.models.order_charges import NC_INTERNAL


class PurchaseOrderLine(models.Model):
    _inherit = ['purchase.order.line', 'nc.order.charge.line.mixin']
    _name = 'purchase.order.line'

    def _nc_is_product_line(self):
        return not self.nc_charge_type_id and super()._nc_is_product_line()

    def _nc_invoice_reach(self):
        return self.product_qty if self.product_id.purchase_method == 'purchase' else self.qty_received

    # ------------------------------------------------------------------ billing
    @api.depends(
        'nc_charge_type_id', 'nc_charge_type_id.order_invoicing',
        'order_id.order_line.invoice_lines.move_id.state', 'order_id.order_line.invoice_lines.quantity',
        'order_id.order_line.qty_received', 'order_id.order_line.product_qty', 'order_id.order_line.price_subtotal',
        'order_id.order_line.tax_ids')
    def _compute_qty_invoiced(self):
        result = super()._compute_qty_invoiced()
        for line in self.filtered(lambda line: line.nc_charge_type_id and line.order_id.state == 'purchase'):
            line.qty_to_invoice = line._nc_charge_qty_to_invoice()
        return result

    def _prepare_account_move_line(self, move=False):
        res = super()._prepare_account_move_line(move)
        if not self.nc_charge_type_id:
            return res
        sign = -1.0 if move and move.move_type == 'in_refund' else 1.0
        return self._nc_charge_invoice_vals(res, sign, move and move.currency_id or None)

    # ------------------------------------------------------------------ what Odoo derives from the product
    def _compute_price_unit_and_date_planned_and_name(self):
        goods = self.filtered(lambda line: not line.nc_charge_type_id)
        return super(PurchaseOrderLine, goods)._compute_price_unit_and_date_planned_and_name()

    def _compute_tax_id(self):
        charges = self.filtered('nc_charge_type_id')
        result = super(PurchaseOrderLine, self - charges)._compute_tax_id()
        for line in charges:
            type_ = line.nc_charge_type_id.sudo()
            if type_.tax_mode == 'fixed' and not line._nc_charge_locked():
                line.tax_ids = line.order_id._nc_charge_type_taxes(type_)
        return result

    # ------------------------------------------------------------------ guards and calculation
    @api.constrains('product_qty', 'nc_charge_type_id')
    def _check_nc_charge_quantity(self):
        self._nc_check_charge_quantity()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._nc_sync_order_charges()
        return lines

    def write(self, vals):
        return self._nc_write_charges(vals, lambda lines, values: super(PurchaseOrderLine, lines).write(values))

    def unlink(self):
        orders = self.order_id
        result = super().unlink()
        if self.env.context.get('nc_charge_form_save') is not NC_INTERNAL:
            orders.exists()._nc_sync_charges()
        return result
