from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # N09 / directive four: offered on the tenant Settings page (Inventory > Invoices and Bills), current company only,
    # through ncollection_core's one table of optional-app settings; the company form keeps its tab for the warehouse.
    nc_invoice_stock_out_mode = fields.Selection(related='company_id.nc_invoice_stock_out_mode', readonly=False)
    nc_invoice_stock_in_mode = fields.Selection(related='company_id.nc_invoice_stock_in_mode', readonly=False)
    # compatibility: read-only summary of the two (writing goes through the two direction fields)
    nc_invoice_stock_mode = fields.Selection(related='company_id.nc_invoice_stock_mode')
    nc_invoice_stock_refund_mode = fields.Selection(related='company_id.nc_invoice_stock_refund_mode',
                                                    readonly=False)
    nc_invoice_stock_post_policy = fields.Selection(related='company_id.nc_invoice_stock_post_policy',
                                                    readonly=False)
