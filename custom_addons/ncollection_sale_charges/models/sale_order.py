# -*- coding: utf-8 -*-
"""Charges and discounts of a quotation / sales order: the rules are in ncollection_account_invoice_layout
(models/order_charges.py); this is the wiring to Odoo's sales order."""
from odoo import api, models
from odoo.addons.ncollection_account_invoice_layout.models.order_charges import NC_INTERNAL


class SaleOrder(models.Model):
    _inherit = ['sale.order', 'nc.order.charges.mixin']
    _name = 'sale.order'

    def _nc_charge_side(self):
        return 'customer'

    def _nc_charge_unlink_ok(self):
        self.ensure_one()
        return self.state != 'sale'

    @api.model_create_multi
    def create(self, vals_list):
        orders = super(SaleOrder, self.with_context(nc_charge_form_save=NC_INTERNAL)).create(vals_list)
        orders = orders.with_env(self.env)
        orders._nc_sync_charges()
        return orders

    def write(self, vals):
        return self._nc_write_with_charges(vals, lambda orders, values: super(SaleOrder, orders).write(values))

    @api.onchange('order_line')
    def _onchange_nc_charges(self):
        self._nc_live_charges()

    @api.depends('order_line.nc_charge_type_id')
    def _compute_nc_discount_totals(self):
        result = super()._compute_nc_discount_totals()
        self._nc_add_charges_to_totals()
        return result

    def _nc_charge_goods(self):
        # the items of a combo carry its price and its delivery, not the combo line itself
        return super()._nc_charge_goods().filtered(lambda line: line.product_id.type != 'combo')

    def _create_invoices(self, grouped=False, final=False, date=None):
        # an amount that was final only because of an invoice cancelled since is up to date again
        self._nc_sync_charges()
        return super()._create_invoices(grouped=grouped, final=final, date=date)

    # Odoo's "Update Prices" / "Update Taxes": the products first, then the charges follow
    def _get_update_prices_lines(self):
        return super()._get_update_prices_lines().filtered(lambda line: not line.nc_charge_type_id)

    def _recompute_prices(self):
        result = super()._recompute_prices()
        self._nc_sync_charges()
        return result

    def _recompute_taxes(self):
        result = super()._recompute_taxes()
        self._nc_sync_charges()
        return result

    def _get_order_lines_to_report(self):
        """PDF and customer portal: charges have their own section under the products."""
        return super()._get_order_lines_to_report().filtered(lambda line: not line.nc_charge_type_id)
