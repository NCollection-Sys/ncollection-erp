from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    # Off by default: an existing company never starts moving stock from
    # its invoices because the module was installed (R04, no silent enable).
    nc_invoice_stock_mode = fields.Selection([
        ('off', 'Off (accounting only)'),
        ('prepare', 'Prepare a linked transfer (validated by the warehouse)'),
        ('immediate', 'Move stock immediately when posted'),
    ], string='Direct invoice stock', default='off', required=True,
        help='Customer invoices and vendor bills NOT linked to a sales or purchase order. '
             '"Prepare" creates a draft delivery / receipt that a warehouse user validates; '
             '"Immediate" validates it when the document is posted. '
             'Documents linked to orders always follow the order and are never moved twice.')
    # A credit note is a financial document; goods coming back is a separate
    # physical fact. Default: credit notes never touch stock.
    nc_invoice_stock_refund_mode = fields.Selection([
        ('none', 'Credit notes never move stock'),
        ('prepare', 'Prepare a return transfer, validated by the warehouse'),
    ], string='Credit notes', default='none', required=True)
    nc_invoice_stock_warehouse_id = fields.Many2one(
        'stock.warehouse', string='Default warehouse for direct invoices',
        check_company=True)
