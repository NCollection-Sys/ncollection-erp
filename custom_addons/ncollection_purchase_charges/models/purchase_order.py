# -*- coding: utf-8 -*-
"""Charges and discounts of an RFQ / purchase order: the rules are in ncollection_account_invoice_layout
(models/order_charges.py); this is the wiring to Odoo's purchase order."""
from collections import defaultdict

from odoo import api, fields, models
from odoo.addons.ncollection_account_invoice_layout.models.order_charges import NC_INTERNAL


class PurchaseOrder(models.Model):
    _inherit = ['purchase.order', 'nc.order.charges.mixin']
    _name = 'purchase.order'

    def _nc_charge_side(self):
        return 'vendor'

    def _nc_charge_unlink_ok(self):
        self.ensure_one()
        return self.state != 'purchase'

    def _nc_charge_line_vals(self):
        return {'date_planned': self.date_planned or self.date_order or fields.Datetime.now()}

    @api.model_create_multi
    def create(self, vals_list):
        orders = super(PurchaseOrder, self.with_context(nc_charge_form_save=NC_INTERNAL)).create(vals_list)
        orders = orders.with_env(self.env)
        orders._nc_sync_charges()
        return orders

    def write(self, vals):
        return self._nc_write_with_charges(vals, lambda orders, values: super(PurchaseOrder, orders).write(values))

    @api.onchange('order_line')
    def _onchange_nc_charges(self):
        self._nc_live_charges()

    @api.depends('order_line.nc_charge_type_id')
    def _compute_nc_discount_totals(self):
        result = super()._compute_nc_discount_totals()
        self._nc_add_charges_to_totals()
        return result

    def action_create_invoice(self, *args, **kwargs):
        # an amount that was final only because of a bill cancelled since is up to date again
        self._nc_sync_charges()
        return super().action_create_invoice(*args, **kwargs)

    def _nc_lines_to_report(self):
        """The product table of the printed document and of the supplier portal: charges have their own section."""
        self.ensure_one()
        return self.order_line.filtered(
            lambda line: (line.display_type or line.product_qty != 0) and not line.nc_charge_type_id)

    def action_merge(self):
        """Merging RFQs: an amount of the same charge adds up, a percentage stays the oldest RFQ's. Odoo itself would
        add the QUANTITIES of the two charge lines."""
        groups = defaultdict(self.browse)
        for rfq in self.filtered(lambda order: order.state in ('draft', 'sent')):
            groups[self._prepare_grouped_data(rfq)] += rfq
        merged = {}
        for rfqs in groups.values():
            if len(rfqs) < 2 or not rfqs.order_line.nc_charge_type_id:
                continue
            values = {}
            for rfq in rfqs.sorted(lambda order: order.date_order):
                for type_, lines in rfq._nc_charge_groups():
                    live = lines.filtered(lambda line: line._nc_qty())
                    if not live:
                        continue
                    if type_ not in values:
                        values[type_] = live[0].nc_charge_value
                    elif type_.value_mode == 'fixed':
                        values[type_] += live[0].nc_charge_value
            rfqs._nc_charge_lines().unlink()
            merged[min(rfqs, key=lambda order: order.date_order)] = values
        result = super().action_merge()
        for order, values in merged.items():
            order._nc_set_charges(values)
        return result
