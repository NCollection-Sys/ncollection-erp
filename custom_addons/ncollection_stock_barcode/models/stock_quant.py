# -*- coding: utf-8 -*-
"""N10: Inventory Adjustments enforced at the ORM.

Odoo's ``stock.quant`` decides "inventory mode" by context + ``stock.group_stock_user`` and then lets any such user
set counted quantities AND apply them (``_apply_inventory`` checks no group; only the list view hides Apply for
non-managers). Anything the screen hides is therefore one RPC away. These checks close that path for every entry
point: the form / list, RPC, import (``load`` -> ``create`` / ``write``), the barcode count, and the action buttons.

Levels (security/inventory_adjustment_security.xml): View < Count < Apply. The superuser and ``sudo()`` callers (the
stock engine's own internal moves) are untouched: deliveries, receipts and returns never go through inventory mode.
The audit is Odoo's own: every applied adjustment is a done stock move to / from the inventory-loss location, with
the user and date on it.
"""
from odoo import api, models
from odoo.exceptions import AccessError

GROUP_VIEW = 'ncollection_stock_barcode.group_inventory_adjustment_view'
GROUP_COUNT = 'ncollection_stock_barcode.group_inventory_adjustment_count'
GROUP_APPLY = 'ncollection_stock_barcode.group_inventory_adjustment_apply'

# The fields that make up a count (stock.quant's own inventory fields). Writing any of them is counting.
COUNT_FIELDS = frozenset({'inventory_quantity', 'inventory_diff_quantity', 'inventory_date', 'user_id',
                          'inventory_quantity_set', 'inventory_quantity_auto_apply'})


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    def _nc_require(self, xmlid, what):
        if self.env.su or self.env.user.has_group(xmlid):
            return
        raise AccessError(self.env._(
            "You are not allowed to %(what)s. Ask for the Inventory Adjustments permission.", what=what))

    def _nc_check_count_vals(self, vals):
        if self.env.su:
            return
        # a raw quantity in inventory mode IS an applied adjustment: checked even without any count field
        if 'quantity' in vals and self._is_inventory_mode():
            self._nc_require(GROUP_APPLY, self.env._("apply an inventory adjustment"))
        keys = set(vals) & COUNT_FIELDS
        if not keys:
            return
        self._nc_require(GROUP_COUNT, self.env._("count inventory"))
        # inventory_quantity_auto_apply IS an applied adjustment (its inverse moves stock at once).
        if 'inventory_quantity_auto_apply' in keys:
            self._nc_require(GROUP_APPLY, self.env._("apply an inventory adjustment"))

    @api.model_create_multi
    def create(self, vals_list):
        if self._is_inventory_mode():
            for vals in vals_list:
                self._nc_check_count_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._nc_check_count_vals(vals)
        return super().write(vals)

    def _apply_inventory(self, *args, **kwargs):
        self._nc_require(GROUP_APPLY, self.env._("apply an inventory adjustment"))
        return super()._apply_inventory(*args, **kwargs)

    def action_apply_inventory(self, date=None):
        self._nc_require(GROUP_APPLY, self.env._("apply an inventory adjustment"))
        return super().action_apply_inventory(date=date)

    def action_apply_all(self):
        self._nc_require(GROUP_APPLY, self.env._("apply an inventory adjustment"))
        return super().action_apply_all()

    def action_set_inventory_quantity(self):
        self._nc_require(GROUP_COUNT, self.env._("count inventory"))
        return super().action_set_inventory_quantity()

    def action_set_inventory_quantity_zero(self):
        self._nc_require(GROUP_COUNT, self.env._("count inventory"))
        return super().action_set_inventory_quantity_zero()

    def action_clear_inventory_quantity(self):
        self._nc_require(GROUP_COUNT, self.env._("count inventory"))
        return super().action_clear_inventory_quantity()

    def action_reset(self):
        self._nc_require(GROUP_COUNT, self.env._("count inventory"))
        return super().action_reset()
