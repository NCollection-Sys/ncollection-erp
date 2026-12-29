# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_construction_segregation = fields.Boolean(
        string='Separate construction duties', default=True,
        help="Whoever submits a construction document cannot approve it, and nobody signs two steps of one document.")
    nc_construction_overrun = fields.Float(
        string='Accepted quantity overrun %', default=0.0,
        help="How far measured work may exceed the approved quantity before a variation is required.")
    nc_construction_one_open = fields.Boolean(
        string='One open document per contract',
        help="A contract has one measurement and one progress certificate in preparation or in review at a time.")
    nc_construction_invoice_progress = fields.Boolean(
        string='Progress on the invoice', default=True,
        help="Each invoice line says how much of the item it certifies, how much is certified to date, and the last "
             "invoice of the item.")
    # an id and not a Many2one: Inventory is an optional application
    nc_construction_consumption_ref = fields.Integer(string='Consumption location', readonly=True, copy=False)

    def _nc_consumption_location(self, date):
        """Where used material goes. Its counterpart account is the policy's, for products valued in real time."""
        self.ensure_one()
        Location = self.env['stock.location'].sudo()
        place = Location.browse(self.nc_construction_consumption_ref).exists() \
            if self.nc_construction_consumption_ref else Location
        if not place:
            place = Location.create({'name': self.env._("Used on construction sites"), 'usage': 'production',
                                     'company_id': self.id})
            self.sudo().nc_construction_consumption_ref = place.id
        if 'valuation_account_id' in Location._fields:
            policy = self.env['ncollection.construction.policy']._for(self, date, 'material_cost_account_id')
            if place.valuation_account_id != policy.material_cost_account_id:
                place.valuation_account_id = policy.material_cost_account_id
        return place

    def _nc_site_operation_type(self, spends):
        self.ensure_one()
        Type = self.env['stock.picking.type'].sudo()
        code = 'NCS' if spends else 'NCT'
        found = Type.search([('company_id', '=', self.id), ('sequence_code', '=', code)], limit=1)
        if not found:
            warehouse = self.env['stock.warehouse'].sudo().search([('company_id', '=', self.id)], limit=1)
            found = Type.create({
                'name': self.env._("Site use") if spends else self.env._("Site transfer"),
                'code': 'outgoing' if spends else 'internal',
                'sequence_code': code, 'warehouse_id': warehouse.id, 'company_id': self.id,
                'default_location_src_id': warehouse.lot_stock_id.id,
                'default_location_dest_id': warehouse.lot_stock_id.id,
                **({'analytic_costs': spends} if 'analytic_costs' in Type._fields else {})})
        return found
