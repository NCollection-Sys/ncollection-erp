from odoo import api, fields, models
from odoo.exceptions import UserError

# move_type -> (direction, picking type field on the warehouse)
DIRECTION = {
    'out_invoice': ('out', 'out_type_id'),
    'in_refund': ('out', 'out_type_id'),
    'in_invoice': ('in', 'in_type_id'),
    'out_refund': ('in', 'in_type_id'),
}


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    nc_stock_move_ids = fields.One2many('stock.move', 'nc_invoice_line_id', string='Stock moves')

    def _nc_is_order_linked(self):
        self.ensure_one()
        if 'sale_line_ids' in self._fields and self.sale_line_ids:
            return True
        if 'purchase_line_id' in self._fields and self.purchase_line_id:
            return True
        move = self.move_id
        # flows that move stock themselves (Point of Sale), or an explicit opt-out
        if 'pos_order_ids' in move._fields and move.pos_order_ids:
            return True
        return bool(move.nc_stock_skip)

    def _nc_stock_eligible(self):
        """Product lines of a storable product that no order already moves."""
        return self.filtered(
            lambda line: line.display_type == 'product' and line.product_id.is_storable
            and line.quantity > 0 and not line._nc_is_order_linked())

    def _nc_covered_qty(self):
        """Quantity (in the line's unit) already planned or moved for this line."""
        self.ensure_one()
        qty = 0.0
        for move in self.nc_stock_move_ids.filtered(lambda m: m.state != 'cancel'):
            qty += move.product_uom._compute_quantity(
                move.quantity if move.state == 'done' else move.product_uom_qty,
                self.product_uom_id, rounding_method='HALF-UP')
        return qty


class AccountMove(models.Model):
    _inherit = 'account.move'

    nc_picking_ids = fields.One2many('stock.picking', 'nc_invoice_id', string='Transfers')
    nc_picking_count = fields.Integer(compute='_compute_nc_picking_count')
    nc_stock_warehouse_id = fields.Many2one(
        'stock.warehouse', string='Warehouse', check_company=True, copy=False,
        help='Warehouse the direct-invoice transfer uses. Empty = the company default.')
    nc_stock_mode = fields.Selection(related='company_id.nc_invoice_stock_mode')
    nc_stock_skip = fields.Boolean(
        'No stock from this document', copy=False,
        help='Set on a duplicate of an order-linked document and on documents whose goods another flow moves.')

    # N09: what the warehouse still has to do, read from the real transfers (never a state of its own)
    nc_stock_status = fields.Selection([
        ('awaiting_receipt', 'Awaiting Receipt'), ('awaiting_delivery', 'Awaiting Delivery'),
        ('partially_available', 'Partially Available'), ('return_required', 'Return Required'),
        ('done', 'Completed'),
    ], string='Stock', compute='_compute_nc_stock_status',
        help='The linked receipt / delivery: what the warehouse still has to validate.')

    @api.depends('nc_picking_ids')
    def _compute_nc_picking_count(self):
        for move in self:
            move.nc_picking_count = len(move.nc_picking_ids)

    @api.depends('nc_picking_ids.state', 'nc_picking_ids.move_ids.quantity', 'move_type')
    def _compute_nc_stock_status(self):
        for move in self:
            pickings = move.sudo().nc_picking_ids.filtered(lambda p: p.state != 'cancel')
            open_ = pickings.filtered(lambda p: p.state != 'done')
            if not pickings:
                move.nc_stock_status = False
            elif not open_:
                move.nc_stock_status = 'done'
            elif move.move_type in ('out_refund', 'in_refund'):
                move.nc_stock_status = 'return_required'
            elif all(p.picking_type_code == 'incoming' for p in open_):
                move.nc_stock_status = 'awaiting_receipt'
            elif any(m.product_uom.compare(m.quantity, 0) > 0
                     for m in open_.move_ids if m.state not in ('cancel', 'done')):
                move.nc_stock_status = 'partially_available' if any(
                    m.product_uom.compare(m.quantity, m.product_uom_qty) < 0
                    for m in open_.move_ids if m.state not in ('cancel', 'done')) else 'awaiting_delivery'
            else:
                move.nc_stock_status = 'awaiting_delivery'

    # ------------------------------------------------------------------
    def _nc_warehouse(self):
        self.ensure_one()
        wh = self.nc_stock_warehouse_id or self.company_id.nc_invoice_stock_warehouse_id
        if not wh:
            wh = self.env['stock.warehouse'].search([('company_id', '=', self.company_id.id)], limit=1)
        if not wh:
            raise UserError(self.env._('Company %s has no warehouse; direct-invoice stock cannot be prepared.',
                                       self.company_id.display_name))
        return wh

    def _nc_sync_stock(self):
        """Create the missing part of the transfer for each eligible line.

        Idempotent: only the quantity not yet covered by a non-cancelled move
        of the same line is added, so posting twice, a reset + re-post, or an
        edit never duplicates stock."""
        for inv in self:
            mode = inv.company_id.nc_invoice_stock_mode
            if mode == 'off' or inv.move_type not in DIRECTION or inv.state != 'posted':
                continue
            since = inv.company_id.nc_invoice_stock_since
            if since and (inv.invoice_date or inv.date) < since:
                continue        # never retroactive (review M1): older documents are in the history report
            is_refund = inv.move_type in ('out_refund', 'in_refund')
            if is_refund and inv.company_id.nc_invoice_stock_refund_mode != 'prepare':
                continue
            # serialise concurrent posts of the same document
            inv.invalidate_recordset(['nc_picking_ids'])
            inv.invoice_line_ids.invalidate_recordset(['nc_stock_move_ids'])
            lines = inv.invoice_line_ids._nc_stock_eligible()
            todo = []
            for line in lines:
                missing = line.quantity - line._nc_covered_qty()
                if line.product_uom_id.compare(missing, 0) > 0:
                    todo.append((line, missing))
            if not todo:
                continue
            direction, type_field = DIRECTION[inv.move_type]
            wh = inv._nc_warehouse()
            ptype = wh[type_field]
            partner = inv.partner_id.with_company(inv.company_id)
            partner_loc = (partner.property_stock_customer if inv.move_type.startswith('out')
                           else partner.property_stock_supplier)
            if direction == 'out':
                src, dest = ptype.default_location_src_id or wh.lot_stock_id, partner_loc
            else:
                src, dest = partner_loc, ptype.default_location_dest_id or wh.lot_stock_id
            picking = self.env['stock.picking'].create({
                'picking_type_id': ptype.id,
                'partner_id': inv.partner_id.id,
                'origin': inv.name,
                'location_id': src.id,
                'location_dest_id': dest.id,
                'company_id': inv.company_id.id,
                'nc_invoice_id': inv.id,
                'move_ids': [(0, 0, {
                    'product_id': line.product_id.id,
                    'product_uom_qty': qty,
                    'product_uom': line.product_uom_id.id,
                    'location_id': src.id,
                    'location_dest_id': dest.id,
                    'company_id': inv.company_id.id,
                    'partner_id': inv.partner_id.id,
                    'origin': inv.name,
                    'nc_invoice_line_id': line.id,
                }) for line, qty in todo],
            })
            picking.action_confirm()
            picking.action_assign()
            if mode == 'immediate' and not is_refund:
                inv._nc_validate_now(picking)
            inv.message_post(body=self.env._('Transfer %s created from this document.', picking._get_html_link()))

    def copy(self, default=None):
        new = super().copy(default)
        for old, dup in zip(self, new):
            # a duplicate of an order-linked document is not a direct sale or purchase
            if any(line._nc_is_order_linked() for line in old.invoice_line_ids):
                dup.nc_stock_skip = True
        return new

    def _nc_validate_now(self, picking):
        """Explicitly configured immediate movement. Tracked products need a
        lot / serial a human must choose: the transfer then stays ready."""
        if any(m.product_id.tracking != 'none' for m in picking.move_ids):
            self.message_post(body=self.env._('Transfer %s waits for lot / serial numbers before it can be validated.',
                                              picking._get_html_link()))
            return
        if picking.picking_type_code == 'outgoing' and (picking.state != 'assigned' or any(
                m.product_uom.compare(m.quantity, m.product_uom_qty) < 0
                for m in picking.move_ids if m.state not in ('cancel', 'done'))):
            # never drive stock negative silently (review M3): a short delivery waits for the warehouse. A PARTLY
            # available delivery is 'assigned' too (D2), so every move must be fully reserved before it is forced.
            self.message_post(body=self.env._(
                'Transfer %s is not validated automatically: not enough stock is available. '
                'The warehouse validates it when the goods are there.', picking._get_html_link()))
            return
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.with_context(skip_backorder=True, skip_sms=True).button_validate()

    # The engine's _post() is never overridden (engine boundary, FPA §6): stock follows the WORKFLOW entry points
    # that post an invoice - action_post, the auto-post cron, the "Post entries" wizard and the reversal wizard.
    # _nc_sync_stock is idempotent, so a document reached twice still gets one transfer.
    def _nc_after_post(self, tolerant=False):
        for inv in self.filtered(lambda m: m.state == 'posted' and m.company_id.nc_invoice_stock_mode != 'off'):
            if not tolerant:
                inv.sudo().with_company(inv.company_id)._nc_sync_stock()
                continue
            # the cron has already committed the posting: one document's stock problem never stops the others,
            # and it is reported on the document instead of being lost (review M2)
            try:
                with self.env.cr.savepoint():
                    inv.sudo().with_company(inv.company_id)._nc_sync_stock()
            except UserError as exc:
                inv.message_post(body=self.env._('No stock transfer was prepared for this document: %s', exc.args[0]))

    def action_post(self):
        res = super().action_post()
        self._nc_after_post()
        return res

    @api.model
    def _autopost_draft_entries(self, batch_size=100):
        candidates = self.search([('state', '=', 'draft'), ('auto_post', '!=', 'no'),
                                  ('date', '<=', fields.Date.context_today(self))])
        res = super()._autopost_draft_entries(batch_size=batch_size)
        candidates.exists()._nc_after_post(tolerant=True)
        return res

    def _nc_cancel_pending_stock(self):
        for inv in self:
            pending = inv.nc_picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
            if pending:
                pending.action_cancel()
            done = inv.nc_picking_ids.filtered(lambda p: p.state == 'done')
            if done:
                inv.message_post(body=self.env._(
                    'This document was reset or cancelled; its validated transfers (%s) are NOT reversed '
                    'automatically. Create a return from the transfer if the goods really came back.',
                    ', '.join(done.mapped('name'))))

    def button_draft(self):
        res = super().button_draft()
        for inv in self:
            inv.sudo().with_company(inv.company_id)._nc_cancel_pending_stock()
        return res

    def button_cancel(self):
        res = super().button_cancel()
        for inv in self:
            inv.sudo().with_company(inv.company_id)._nc_cancel_pending_stock()
        return res

    def action_nc_view_pickings(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('stock.action_picking_tree_all')
        action['domain'] = [('nc_invoice_id', '=', self.id)]
        action['context'] = {'create': False}
        if len(self.nc_picking_ids) == 1:
            action.update(view_mode='form', views=[(False, 'form')], res_id=self.nc_picking_ids.id)
        return action
