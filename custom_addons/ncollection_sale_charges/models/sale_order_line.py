# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.addons.ncollection_account_invoice_layout.models.order_charges import NC_INTERNAL


class SaleOrderLine(models.Model):
    _inherit = ['sale.order.line', 'nc.order.charge.line.mixin']
    _name = 'sale.order.line'

    def _nc_is_product_line(self):
        return not self.nc_charge_type_id and super()._nc_is_product_line()

    def _nc_invoice_reach(self):
        if self.product_id.invoice_policy == 'order':
            return self.product_uom_qty
        return self.qty_delivered

    # ------------------------------------------------------------------ invoicing
    @api.depends(
        'nc_charge_type_id', 'nc_charge_type_id.order_invoicing',
        'order_id.order_line.qty_invoiced', 'order_id.order_line.qty_delivered',
        'order_id.order_line.product_uom_qty', 'order_id.order_line.price_subtotal', 'order_id.order_line.tax_ids')
    def _compute_qty_to_invoice(self):
        charges = self.filtered(lambda line: line.nc_charge_type_id and line.state == 'sale')
        result = super(SaleOrderLine, self - charges)._compute_qty_to_invoice()
        for line in charges:
            line.qty_to_invoice = line._nc_charge_qty_to_invoice()
        return result

    def _can_be_invoiced_alone(self):
        return super()._can_be_invoiced_alone() and not self.nc_charge_type_id

    def _prepare_invoice_line(self, **optional_values):
        res = super()._prepare_invoice_line(**optional_values)
        return self._nc_charge_invoice_vals(res) if self.nc_charge_type_id else res

    # ------------------------------------------------------------------ what Odoo derives from the product
    def _compute_price_unit(self):
        return super(SaleOrderLine, self.filtered(lambda line: not line.nc_charge_type_id))._compute_price_unit()

    def _compute_discount(self):
        return super(SaleOrderLine, self.filtered(lambda line: not line.nc_charge_type_id))._compute_discount()

    def _compute_name(self):
        return super(SaleOrderLine, self.filtered(lambda line: not line.nc_charge_type_id))._compute_name()

    def _compute_tax_ids(self):
        charges = self.filtered('nc_charge_type_id')
        result = super(SaleOrderLine, self - charges)._compute_tax_ids()
        for line in charges:
            type_ = line.nc_charge_type_id.sudo()
            if type_.tax_mode == 'fixed' and not line._nc_charge_locked():
                line.tax_ids = line.order_id._nc_charge_type_taxes(type_)
        return result

    def _is_line_in_section(self, line):
        return super()._is_line_in_section(line) and not line.nc_charge_type_id

    # ------------------------------------------------------------------ guards and calculation
    @api.constrains('product_uom_qty', 'nc_charge_type_id')
    def _check_nc_charge_quantity(self):
        self._nc_check_charge_quantity()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._nc_sync_order_charges()
        return lines

    def write(self, vals):
        return self._nc_write_charges(vals, lambda lines, values: super(SaleOrderLine, lines).write(values))

    def unlink(self):
        orders = self.order_id
        result = super().unlink()
        if self.env.context.get('nc_charge_form_save') is not NC_INTERNAL:
            orders.exists()._nc_sync_charges()
        return result
