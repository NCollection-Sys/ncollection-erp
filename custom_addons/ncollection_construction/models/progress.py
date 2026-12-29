# -*- coding: utf-8 -*-
"""One period of a work item, on a measurement or on a certificate."""
from odoo import api, fields, models


class ConstructionProgressLine(models.AbstractModel):
    """A quantity of a work item, entered as a quantity or as a share of the item: each fills the other. The quantity
    is what is kept, signed and paid; the share is always worked out from it, so the two never disagree."""
    _name = 'ncollection.construction.progress.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Progress of a work item'

    percent = fields.Float(string='% of the item', compute='_compute_percent', inverse='_inverse_percent',
                           help="This period as a share of the contract quantity. Fill the share or the quantity: "
                                "the other follows.")
    quantity = fields.Float(digits='Product Unit')
    approved_qty = fields.Float(string='Contract quantity when approved', readonly=True, digits='Product Unit',
                                copy=False)

    def _contract_quantity(self):
        """The item's contract quantity. An approved document keeps the one it was signed with."""
        self.ensure_one()
        return self.approved_qty if self._document().state == 'approved' else self.item_id.planned_qty

    @api.depends('quantity', 'approved_qty', 'item_id.planned_qty')
    def _compute_percent(self):
        for line in self:
            whole = line._contract_quantity()
            line.percent = 100.0 * line.quantity / whole if whole else 0.0

    def _inverse_percent(self):
        for line in self:
            line.quantity = line._contract_quantity() * line.percent / 100.0

    @api.onchange('percent')
    def _onchange_percent(self):
        for line in self:
            whole = line._contract_quantity()
            if abs(whole * line.percent / 100.0 - line.quantity) > 1e-9:
                line.quantity = whole * line.percent / 100.0

    @api.model
    def _quantity_first(self, vals):
        """A form sends both: the quantity is the one that counts."""
        return {k: v for k, v in vals.items() if k != 'percent'} if {'quantity', 'percent'} <= set(vals) else vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._quantity_first(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._quantity_first(vals))
