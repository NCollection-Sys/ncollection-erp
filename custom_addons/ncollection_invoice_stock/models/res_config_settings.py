from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # N09: offered on the tenant Settings page (Inventory), current company only, through ncollection_core's one
    # table of optional-app settings; the company form keeps its tab for the warehouse.
    nc_invoice_stock_mode = fields.Selection(related='company_id.nc_invoice_stock_mode', readonly=False)
    nc_invoice_stock_refund_mode = fields.Selection(related='company_id.nc_invoice_stock_refund_mode',
                                                    readonly=False)
    nc_invoice_stock_post_policy = fields.Selection(related='company_id.nc_invoice_stock_post_policy',
                                                    readonly=False)
