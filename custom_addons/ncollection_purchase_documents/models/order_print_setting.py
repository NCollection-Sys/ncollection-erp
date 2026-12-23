# -*- coding: utf-8 -*-
"""REQ-006 C4: Print Settings of ONE request for quotation / purchase order.

The invoice's feature; the shared settings and their rules are in nc.print.setting.mixin (ncollection_core).
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PurchasePrintSetting(models.Model):
    _name = 'ncollection.purchase.print.setting'
    _inherit = ['nc.print.setting.mixin']
    _description = 'Print Settings of one request for quotation / purchase order'
    _check_company_auto = True
    _nc_document_field = 'order_id'

    order_id = fields.Many2one('purchase.order', required=True, ondelete='cascade', index=True, readonly=True)
    company_id = fields.Many2one(related='order_id.company_id', store=True, index=True)
    template_id = fields.Many2one(
        'ncollection.document.type', string='Print Template', domain="[('report_ids.model', '=', 'purchase.order')]",
        help="Print this document with another Print Template (its colours, sections and columns).")
    stamp_mode = fields.Selection(related='order_id.nc_stamp_mode', readonly=False, string='Document Stamp')
    stamp_editable = fields.Boolean(related='order_id.nc_stamp_mode_editable')
    stamp_default_on = fields.Boolean(related='order_id.nc_stamp_default_on')

    _order_unique = models.Constraint('UNIQUE(order_id)', 'A document has one set of Print Settings.')

    @api.constrains('template_id')
    def _check_template(self):
        for rec in self.filtered('template_id'):
            if 'purchase.order' not in rec.template_id.sudo().report_ids.mapped('model'):
                raise ValidationError(self.env._("%s is not a Print Template of this kind of document.",
                                                 rec.template_id.display_name))
