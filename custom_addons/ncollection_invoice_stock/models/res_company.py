from odoo import api, fields, models

# The two directions of direct-invoice stock (Owner directive four, requirement 3). Each is chosen on its own, per
# company: customer invoices move goods OUT (delivery), vendor bills move goods IN (receipt).
#   off       - accounting only, no stock operation
#   prepare   - "Warehouse operation": a delivery / receipt is created; on-hand changes only when a warehouse user
#               validates it
#   immediate - "Automatic": the operation is created AND validated when the document is posted, only when nothing is
#               missing (stock fully available for a delivery, no lot / serial to choose); otherwise it waits, pending,
#               for the warehouse - never negative stock, never an invented lot
STOCK_MODES = [
    ('off', 'Off (accounting only)'),
    ('prepare', 'Warehouse operation (validated by the warehouse)'),
    ('immediate', 'Automatic (validated when the document is posted)'),
]


class ResCompany(models.Model):
    _inherit = 'res.company'

    # R04, approved policy (kept by the Owner directive's "unless an approved existing company policy specifies
    # otherwise"): OFF by default for every company. Installing or upgrading never starts moving stock from invoices.
    nc_invoice_stock_out_mode = fields.Selection(
        STOCK_MODES, string='Customer invoices: outgoing stock', default='off', required=True,
        help='Customer invoices NOT linked to a sales order (storable products). '
             '"Warehouse operation" creates a delivery that a warehouse user validates; on-hand stock changes only '
             'then. "Automatic" creates and validates the delivery when the invoice is posted, only if the whole '
             'quantity is available (and no lot / serial must be chosen); otherwise the delivery waits for the '
             'warehouse. Invoices linked to a sales order always follow the order\'s own delivery.')
    nc_invoice_stock_in_mode = fields.Selection(
        STOCK_MODES, string='Vendor bills: incoming stock', default='off', required=True,
        help='Vendor bills NOT linked to a purchase order (storable products). '
             '"Warehouse operation" creates a receipt that a warehouse user validates; on-hand stock changes only '
             'then. "Automatic" creates and validates the receipt when the bill is posted (a lot / serial product '
             'waits for the warehouse: numbers are never invented). Bills linked to a purchase order always follow '
             'the order\'s own receipts.')
    # Compatibility (pre-directive single switch, still written by older scripts / tests): reading it gives the common
    # mode, or 'mixed' when the two directions differ; writing it sets BOTH directions.
    nc_invoice_stock_mode = fields.Selection(
        STOCK_MODES + [('mixed', 'Different for invoices and bills')], string='Direct invoice stock',
        compute='_compute_nc_invoice_stock_mode', inverse='_inverse_nc_invoice_stock_mode',
        help='Summary of the two direct-invoice stock settings. Setting it applies the same mode to customer invoices '
             'and vendor bills.')
    # A credit note is a financial document; goods coming back is a separate
    # physical fact. Default: credit notes never touch stock.
    nc_invoice_stock_refund_mode = fields.Selection([
        ('none', 'Credit notes never move stock'),
        ('prepare', 'Prepare a return transfer, validated by the warehouse'),
    ], string='Credit notes', default='none', required=True)
    # N09 final policy: what may be posted when a direct customer invoice asks for more than the warehouse has free.
    # Default 'allow' = the behaviour every company had before this setting existed (no silent tightening).
    nc_invoice_stock_post_policy = fields.Selection([
        ('allow', 'Allow posting (no stock check)'),
        ('warn', 'Allow posting, warn and record it as an advance invoice'),
        ('block', 'Require available stock; only authorised users may invoice in advance'),
    ], string='Invoicing before stock', default='allow', required=True,
        help='Customer invoices NOT linked to a sales order, for storable products, when the warehouse does not have '
             'the quantity free. Posting such an invoice books the cost of goods sold now (Odoo standard), before the '
             'goods leave. "Warn" posts it and marks it as an advance invoice; "Require available stock" refuses it '
             'unless the user holds "Advance invoicing before stock". Services and consumables are never checked.')
    nc_invoice_stock_warehouse_id = fields.Many2one(
        'stock.warehouse', string='Default warehouse for direct invoices',
        check_company=True)
    # R04 / review M1: the day a mode was switched on. A document dated before it never creates stock, even when
    # it is reset and posted again later: old documents are reviewed in the history, never moved retroactively.
    nc_invoice_stock_since = fields.Date(
        string='Direct invoice stock since', readonly=True, copy=False,
        help='Set when direct invoice stock is switched on. Documents dated before this day never move stock.')

    _NC_MODE_FIELDS = ('nc_invoice_stock_out_mode', 'nc_invoice_stock_in_mode')

    @api.depends('nc_invoice_stock_out_mode', 'nc_invoice_stock_in_mode')
    def _compute_nc_invoice_stock_mode(self):
        for company in self:
            out, in_ = company.nc_invoice_stock_out_mode, company.nc_invoice_stock_in_mode
            company.nc_invoice_stock_mode = out if out == in_ else 'mixed'

    def _inverse_nc_invoice_stock_mode(self):
        for company in self:
            if company.nc_invoice_stock_mode and company.nc_invoice_stock_mode != 'mixed':
                company.write({'nc_invoice_stock_out_mode': company.nc_invoice_stock_mode,
                               'nc_invoice_stock_in_mode': company.nc_invoice_stock_mode})

    def _nc_stock_mode_for(self, move_type):
        """The mode that governs a document type: customer invoices and their credit notes follow the OUTGOING
        setting, vendor bills and their refunds the INCOMING one. 'off' for anything else."""
        self.ensure_one()
        if move_type in ('out_invoice', 'out_refund'):
            return self.nc_invoice_stock_out_mode
        if move_type in ('in_invoice', 'in_refund'):
            return self.nc_invoice_stock_in_mode
        return 'off'

    def _nc_stock_any_on(self):
        self.ensure_one()
        return self.nc_invoice_stock_out_mode != 'off' or self.nc_invoice_stock_in_mode != 'off'

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]
        for vals in vals_list:
            legacy = vals.pop('nc_invoice_stock_mode', None)
            if legacy and legacy != 'mixed':
                for name in self._NC_MODE_FIELDS:
                    vals.setdefault(name, legacy)
        companies = super().create(vals_list)
        on = companies.filtered(lambda c: c._nc_stock_any_on() and not c.nc_invoice_stock_since)
        if on:
            super(ResCompany, on.sudo()).write({'nc_invoice_stock_since': fields.Date.context_today(self)})
        return companies

    def write(self, vals):
        vals = dict(vals)
        legacy = vals.pop('nc_invoice_stock_mode', None)
        if legacy and legacy != 'mixed':
            for name in self._NC_MODE_FIELDS:
                vals.setdefault(name, legacy)
        switching_on = any(vals.get(name) and vals[name] != 'off' for name in self._NC_MODE_FIELDS)
        switched_on = self.filtered(lambda c: not c._nc_stock_any_on()) if switching_on else self.browse()
        res = super().write(vals)
        if switched_on:
            # a system stamp (readonly field), set only after the caller's own write of the mode was allowed:
            # elevated, so a Workspace Administrator's delegated change of the mode is not refused here (N09)
            super(ResCompany, switched_on.sudo()).write({'nc_invoice_stock_since': fields.Date.context_today(self)})
        return res
