# -*- coding: utf-8 -*-
from odoo import api, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _nc_source_order_charge_types(self):
        orders = self.sudo().invoice_line_ids.purchase_line_id.order_id
        return super()._nc_source_order_charge_types() | orders.order_line.nc_charge_type_id.with_env(self.env)


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    @api.constrains('purchase_line_id')
    def _check_nc_order_charge_link(self):
        """Linking a line to the order's charge afterwards counts like invoicing it."""
        self._check_nc_order_charge_once()
