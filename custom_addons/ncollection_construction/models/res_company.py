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
    # an id and not a Many2one: Inventory is an optional application
    nc_construction_consumption_ref = fields.Integer(string='Consumption location', readonly=True, copy=False)
