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
    # R04 / review M1: the day the mode was switched on. A document dated before it never creates stock, even when
    # it is reset and posted again later: old documents are reviewed in the history, never moved retroactively.
    nc_invoice_stock_since = fields.Date(
        string='Direct invoice stock since', readonly=True, copy=False,
        help='Set when direct invoice stock is switched on. Documents dated before this day never move stock.')

    def write(self, vals):
        if vals.get('nc_invoice_stock_mode') and vals['nc_invoice_stock_mode'] != 'off':
            switched_on = self.filtered(lambda c: c.nc_invoice_stock_mode == 'off')
            res = super().write(vals)
            if switched_on:
                # a system stamp (readonly field), set only after the caller's own write of the mode was allowed:
                # elevated, so a Workspace Administrator's delegated change of the mode is not refused here (N09)
                super(ResCompany, switched_on.sudo()).write(
                    {'nc_invoice_stock_since': fields.Date.context_today(self)})
            return res
        return super().write(vals)
