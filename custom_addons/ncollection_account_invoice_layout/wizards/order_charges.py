# -*- coding: utf-8 -*-
"""The Charges & Discounts dialog of a quotation / sales order / RFQ / purchase order: one row per definition of the
company. Nothing is decided here: applying calls ``_nc_set_charges`` of the order, which checks every rule again."""
from odoo import api, fields, models
from odoo.exceptions import UserError

ORDER_MODELS = ('sale.order', 'purchase.order')


class OrderCharges(models.TransientModel):
    _name = 'ncollection.order.charges'
    _description = 'Charges and discounts of an order'

    res_model = fields.Char(required=True, readonly=True)
    res_id = fields.Integer(required=True, readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    line_ids = fields.One2many('ncollection.order.charges.line', 'wizard_id', string='Charges & Discounts')

    def _nc_order(self):
        self.ensure_one()
        if self.res_model not in ORDER_MODELS or self.res_model not in self.env:
            raise UserError(self.env._("Charges belong to a quotation or an order."))
        order = self.env[self.res_model].browse(self.res_id).exists()
        order._nc_check_charges_editable()
        return order

    @api.model_create_multi
    def create(self, vals_list):
        wizards = super().create([
            {key: vals[key] for key in ('res_model', 'res_id') if key in vals} for vals in vals_list])
        for wizard in wizards:
            order = wizard._nc_order()
            wizard.currency_id = order.currency_id
            groups = {type_.id: lines for type_, lines in order._nc_charge_groups()}
            rows = []
            for type_ in order._nc_available_charge_types().sudo().sorted(lambda t: (t.sequence, t.id)):
                lines = groups.get(type_.id, order.order_line.browse())
                live = lines.filtered(lambda line: line._nc_qty())
                rows.append((0, 0, {
                    'type_id': type_.id, 'selected': bool(live), 'final': bool(lines) and lines._nc_charge_locked(),
                    'value': live[0].nc_charge_value if live else type_.default_value,
                    'amount': sum(live.mapped('price_subtotal'))}))
            wizard.line_ids = rows
        return wizards

    def action_apply(self):
        order = self._nc_order()
        order._nc_set_charges({line.type_id: line.value if line.selected else None for line in self.line_ids})
        return {'type': 'ir.actions.act_window_close'}


class OrderChargesLine(models.TransientModel):
    _name = 'ncollection.order.charges.line'
    _description = 'Charge or discount offered on an order'

    wizard_id = fields.Many2one('ncollection.order.charges', required=True, ondelete='cascade')
    currency_id = fields.Many2one(related='wizard_id.currency_id')
    type_id = fields.Many2one('ncollection.invoice.adjustment.type', string='Charge / discount', required=True,
                              readonly=True, ondelete='cascade')
    kind = fields.Selection(related='type_id.kind')
    value_mode = fields.Selection(related='type_id.value_mode', string='Type')
    selected = fields.Boolean(string='On this document')
    value = fields.Float(digits=(16, 4), help="An amount, or a percentage when the definition is a percentage.")
    amount = fields.Monetary(string='Now', readonly=True, help="The amount on the document now, before tax.")
    final = fields.Boolean(string='Invoiced', readonly=True, help="Already on an invoice: the value is final.")

    @api.onchange('value')
    def _onchange_value(self):
        for line in self:
            if line.value and not line.final:
                line.selected = True
