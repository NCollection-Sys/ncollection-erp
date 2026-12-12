"""Owner directive four, requirement 3 (section 4.8): the audit trail of invoice-to-stock automation.

One append-only row per thing that happened to the stock operation of a direct invoice / bill: created, validated
(automatically at posting, or by a warehouse user), left pending (and why), cancelled, or failed (and why). It records
the origin document, operation type, company, responsible user, the dates (row date = event date; the operation's own
creation and validation dates stay on the transfer) and the quantity. Rows are written by the engine only (sudo); no
user - not even an administrator through the ORM - can edit or delete one.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

OPERATIONS = [
    ('delivery', 'Delivery (customer invoice)'),
    ('receipt', 'Receipt (vendor bill)'),
    ('customer_return', 'Customer return (credit note)'),
    ('vendor_return', 'Return to supplier (vendor refund)'),
]


class InvoiceStockEvent(models.Model):
    _name = 'ncollection.invoice.stock.event'
    _description = 'Invoice stock automation event'
    _order = 'id desc'
    _rec_name = 'move_id'

    move_id = fields.Many2one('account.move', string='Origin document', readonly=True, index=True,
                              ondelete='set null')
    document = fields.Char(readonly=True, help='Number of the origin document, kept if it is deleted.')
    picking_id = fields.Many2one('stock.picking', string='Stock operation', readonly=True, index=True,
                                 ondelete='set null')
    company_id = fields.Many2one('res.company', readonly=True, required=True, index=True)
    user_id = fields.Many2one('res.users', string='Responsible user', readonly=True)
    operation = fields.Selection(OPERATIONS, readonly=True)
    mode = fields.Selection([('prepare', 'Warehouse operation'), ('immediate', 'Automatic')], readonly=True)
    event = fields.Selection([
        ('created', 'Created'), ('validated', 'Validated'), ('pending', 'Left pending'),
        ('cancelled', 'Cancelled'), ('failed', 'Failed'),
    ], readonly=True, required=True)
    automatic = fields.Boolean('Automatic validation', readonly=True)
    quantity = fields.Float(readonly=True, digits='Product Unit',
                            help='Total quantity of the operation, in the units of its lines.')
    state = fields.Char('Operation status', readonly=True)
    reason = fields.Text(readonly=True)
    date = fields.Datetime(readonly=True, default=fields.Datetime.now, required=True)

    @api.model
    def _nc_operation(self, move_type):
        return {'out_invoice': 'delivery', 'in_invoice': 'receipt',
                'out_refund': 'customer_return', 'in_refund': 'vendor_return'}.get(move_type)

    @api.model
    def _nc_log(self, invoice, event, picking=None, reason=None, automatic=False):
        picking = picking or self.env['stock.picking']
        mode = invoice.company_id._nc_stock_mode_for(invoice.move_type)
        return self.sudo().create({
            'move_id': invoice.id, 'document': invoice.name, 'picking_id': picking.id,
            'company_id': invoice.company_id.id,
            'user_id': self.env.user.id, 'operation': self._nc_operation(invoice.move_type),
            'mode': mode if mode in ('prepare', 'immediate') else False, 'event': event, 'automatic': automatic,
            'quantity': sum(m.quantity if picking.state == 'done' else m.product_uom_qty
                            for m in picking.move_ids.filtered(lambda m: m.state != 'cancel')) if picking else 0.0,
            'state': picking.state if picking else False, 'reason': reason or False,
        })

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._('Stock automation events are recorded by the system only.'))
        return super().create(vals_list)

    def write(self, vals):
        if vals:
            raise UserError(self.env._('Stock automation events cannot be changed.'))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(self.env._('Stock automation events cannot be deleted.'))
