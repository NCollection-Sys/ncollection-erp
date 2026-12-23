from odoo import api, fields, models
from odoo.exceptions import UserError
from .stock import AUTOMATIC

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

    def _nc_is_order_linked(self, real_only=False):
        self.ensure_one()
        # a yes / no question, asked while ANY user duplicates or reverses an entry: the answer must not need read
        # access to Sales, Purchase or Point of Sale (it was an access error for a user without Point of Sale)
        self = self.sudo()  # noqa: PLW0642
        if 'sale_line_ids' in self._fields and self.sale_line_ids:
            return True
        if 'purchase_line_id' in self._fields and self.purchase_line_id:
            return True
        move = self.move_id
        # flows that move stock themselves (Point of Sale), or an explicit opt-out
        if 'pos_order_ids' in move._fields and move.pos_order_ids:
            return True
        # the opt-out only stops TRANSFER creation; the posting check honours real links only (r16 review: a
        # duplicate of an order-linked invoice carries the flag but its edited lines are linked to nothing)
        return not real_only and bool(move.nc_stock_skip)

    def _nc_stock_eligible(self, for_policy=False):
        """Product lines of a storable product that no order already moves."""
        return self.filtered(
            lambda line: line.display_type == 'product' and line.product_id.is_storable
            and line.quantity > 0 and not line._nc_is_order_linked(real_only=for_policy))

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
    # the setting that governs THIS document: outgoing for customer invoices / credit notes, incoming for vendor bills
    nc_stock_mode = fields.Selection(
        [('off', 'Off'), ('prepare', 'Warehouse operation'), ('immediate', 'Automatic')],
        compute='_compute_nc_stock_mode', string='Direct invoice stock')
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

    # N09 final policy: an invoice posted while the warehouse did not have the goods free. Odoo books COGS at posting
    # (anglo-saxon), so such an invoice recognises cost before the delivery: it is marked, by whom, and why - never
    # hidden, never re-valued. The accounting entries themselves are Odoo's own and unchanged.
    nc_stock_advance = fields.Boolean(
        'Advance invoice (before stock)', readonly=True, copy=False, tracking=True,
        help='Posted while the warehouse did not have the full quantity free: cost of goods sold was booked before '
             'the goods left.')
    nc_stock_advance_user_id = fields.Many2one('res.users', 'Advance invoice posted by', readonly=True, copy=False)
    nc_stock_advance_note = fields.Text('Stock shortfall at posting', readonly=True, copy=False)
    nc_stock_shortfall = fields.Text(
        'Stock shortfall', compute='_compute_nc_stock_shortfall',
        help='Draft customer invoice: storable products the warehouse does not have free for this invoice.')
    nc_stock_timing_note = fields.Char(compute='_compute_nc_stock_timing_note')

    @api.depends('move_type', 'company_id.nc_invoice_stock_out_mode', 'company_id.nc_invoice_stock_in_mode')
    def _compute_nc_stock_mode(self):
        for move in self:
            move.nc_stock_mode = move.company_id._nc_stock_mode_for(move.move_type) if move.company_id else 'off'

    @api.depends('state', 'move_type', 'invoice_line_ids.product_id', 'invoice_line_ids.quantity',
                 'invoice_line_ids.product_uom_id', 'nc_stock_warehouse_id', 'company_id')
    def _compute_nc_stock_shortfall(self):
        for move in self:
            move.nc_stock_shortfall = False
            if move.state == 'draft' and move._nc_policy_applies():
                short = move._nc_shortfalls()
                move.nc_stock_shortfall = move._nc_shortfall_text(short) if short else False

    @api.depends('nc_stock_status', 'move_type', 'state')
    def _compute_nc_stock_timing_note(self):
        for move in self:
            note = False
            if move.state == 'posted' and move.nc_stock_status in ('awaiting_delivery', 'partially_available') \
                    and move.move_type == 'out_invoice':
                note = self.env._('Cost of goods sold is already booked; the goods have not left the warehouse yet. '
                                  'Validate the delivery to align stock with the books.')
            elif move.state == 'posted' and move.nc_stock_status == 'awaiting_receipt' \
                    and move.move_type == 'in_invoice':
                note = self.env._('The stock account is already debited; the goods have not been received yet. '
                                  'Validate the receipt to align stock with the books.')
            move.nc_stock_timing_note = note

    # ------------------------------------------------------------------ N09 final policy
    def _nc_policy_applies(self):
        """A direct CUSTOMER invoice under a stock mode: the only document whose posting books COGS before delivery."""
        self.ensure_one()
        company = self.company_id
        if self.move_type != 'out_invoice' or company.nc_invoice_stock_out_mode == 'off':
            return False
        # r16 security review M2: neither invoice_date nor the (editable) accounting date can dodge the check - the
        # policy is about posting NOW, so it applies to every draft posted while a stock mode is on.
        return True

    def _nc_pending_direct_demand(self, product, wh):
        """Units of `product` (product unit) that OTHER direct invoices already promised from `wh` but that are not
        reserved yet (Prepare-mode transfers wait unreserved): free_qty does not subtract them (r16 review M1)."""
        moves = self.env['stock.move'].sudo().search([
            ('product_id', '=', product.id), ('nc_invoice_line_id', '!=', False),
            ('nc_invoice_line_id.move_id', 'not in', self.ids),
            ('state', 'not in', ('done', 'cancel', 'draft')),
            ('location_id', 'child_of', wh.lot_stock_id.id),
            ('location_dest_id.usage', 'in', ('customer', 'transit', 'inventory')),
        ])
        return sum(max(m.product_qty - m.product_uom._compute_quantity(m.quantity, product.uom_id), 0.0)
                   for m in moves)

    def _nc_shortfalls(self, consumed=None):
        """[(product, needed, free)] in the product's unit, for the eligible lines' quantity not yet covered by a
        transfer, against what the invoice's warehouse has FREE (on hand minus reservations, minus the unreserved
        demand of other direct invoices, minus what earlier invoices of the same posting batch took: `consumed`,
        {(product, warehouse): qty}, updated in place)."""
        self.ensure_one()
        # read-only lookup of order links, transfers and warehouse stock: an invoicing user may hold neither
        # Inventory nor Point of Sale rights (found in the r16 browser acceptance: the form failed on pos_order_ids)
        inv = self.sudo().with_company(self.company_id)
        consumed = {} if consumed is None else consumed
        needed = {}
        for line in inv.invoice_line_ids._nc_stock_eligible(for_policy=True):
            missing = line.quantity - line._nc_covered_qty()
            if line.product_uom_id.compare(missing, 0) <= 0:
                continue
            qty = line.product_uom_id._compute_quantity(missing, line.product_id.uom_id, rounding_method='HALF-UP')
            needed[line.product_id] = needed.get(line.product_id, 0.0) + qty
        if not needed:
            return []
        try:
            wh = inv._nc_warehouse()
        except UserError:
            return [(product, qty, 0.0) for product, qty in needed.items()]
        result = []
        for product, qty in needed.items():
            key = (product.id, wh.id)
            free = product.sudo().with_company(self.company_id).with_context(location=wh.lot_stock_id.id).free_qty
            free -= inv._nc_pending_direct_demand(product, wh) + consumed.get(key, 0.0)
            free = max(free, 0.0)
            consumed[key] = consumed.get(key, 0.0) + qty
            if product.uom_id.compare(qty, free) > 0:
                result.append((product, qty, free))
        return result

    def _nc_shortfall_text(self, shortfalls):
        return '\n'.join(self.env._('%(product)s: %(needed)s %(unit)s needed, %(free)s free',
                                    product=product.display_name, needed=round(needed, 4), free=round(free, 4),
                                    unit=product.uom_id.name)
                         for product, needed, free in shortfalls)

    _NC_ADVANCE_FIELDS = ('nc_stock_advance', 'nc_stock_advance_user_id', 'nc_stock_advance_note')

    # server-only fields: the advance trail, and the stock opt-out (r16 security review H1: a client setting
    # nc_stock_skip would take the invoice out of the posting check with no trail at all)
    _NC_SERVER_FIELDS = _NC_ADVANCE_FIELDS + ('nc_stock_skip',)

    @api.model_create_multi
    def create(self, vals_list):
        # r16 review: create (RPC, import, default_ context) could forge the trail as well as write
        if not self.env.su:
            vals_list = [{k: v for k, v in vals.items() if k not in self._NC_SERVER_FIELDS} for vals in vals_list]
        return super().create(vals_list)

    def write(self, vals):
        # the advance-invoice trail is written by the posting check only (sudo); a client can neither set nor clear it
        if not self.env.su and any(f in vals for f in self._NC_SERVER_FIELDS):
            vals = {k: v for k, v in vals.items() if k not in self._NC_SERVER_FIELDS}
        return super().write(vals)

    def _nc_check_post_policy(self):
        """Before posting: refuse an invoice that would book COGS for goods the warehouse does not have, unless the
        user is authorised. Returns {invoice: shortfall text} to mark as advance invoices once actually posted.
        'allow' (the default) changes nothing. Called by every workflow entry point that posts a direct invoice (the
        button, "Post entries" wizard, auto-post cron); it never alters what the engine books."""
        authorised = self.env.user.has_group('ncollection_invoice_stock.group_advance_invoice')
        to_mark = {}
        consumed = {}       # one posting batch cannot promise the same free units twice (r16 review M1)
        for inv in self:
            policy = inv.company_id.nc_invoice_stock_post_policy
            if policy == 'allow' or inv.state != 'draft' or not inv._nc_policy_applies():
                continue
            short = inv._nc_shortfalls(consumed)
            if not short:
                continue
            text = inv._nc_shortfall_text(short)
            if policy == 'block' and not authorised:
                raise UserError(self.env._(
                    'Invoice %(name)s cannot be posted: the warehouse does not have these goods free.\n%(lines)s\n\n'
                    'Posting would book the cost of goods sold before the goods leave. Receive the goods first, '
                    'reduce the quantity, or ask a user with "Advance invoicing before stock" to post it.',
                    name=inv.display_name, lines=text))
            to_mark[inv] = text
        return to_mark

    def _nc_mark_advance(self, to_mark):
        for inv, text in to_mark.items():
            if inv.state != 'posted':
                continue        # skipped or not posted by the engine: no trail on a draft
            policy = inv.company_id.nc_invoice_stock_post_policy
            inv.sudo().write({'nc_stock_advance': True, 'nc_stock_advance_user_id': self.env.user.id,
                              'nc_stock_advance_note': text})
            inv.message_post(body=self.env._(
                'Advance invoice: posted by %(user)s before the goods were available (policy: %(policy)s). '
                'Cost of goods sold is booked now; the delivery follows when the stock arrives.\n%(lines)s',
                user=self.env.user.name, lines=text,
                policy=dict(inv.company_id._fields['nc_invoice_stock_post_policy']._description_selection(
                    self.env))[policy]))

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
            mode = inv.company_id._nc_stock_mode_for(inv.move_type)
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
            Event = self.env['ncollection.invoice.stock.event']
            Event._nc_log(inv, 'created', picking)
            if mode == 'immediate' and not is_refund:
                reason = inv._nc_validate_now(picking)
                if reason:
                    Event._nc_log(inv, 'pending', picking, reason=reason)
            inv.message_post(body=self.env._('Transfer %s created from this document.', picking._get_html_link()))

    def copy(self, default=None):
        new = super().copy(default)
        for old, dup in zip(self, new):
            # a duplicate of an order-linked document is not a direct sale or purchase
            if any(line._nc_is_order_linked() for line in old.invoice_line_ids):
                dup.sudo().nc_stock_skip = True
        return new

    def _nc_validate_now(self, picking):
        """Explicitly configured immediate movement. Tracked products need a
        lot / serial a human must choose: the transfer then stays ready."""
        if any(m.product_id.tracking != 'none' for m in picking.move_ids):
            self.message_post(body=self.env._('Transfer %s waits for lot / serial numbers before it can be validated.',
                                              picking._get_html_link()))
            return self.env._('Lot / serial numbers must be chosen by the warehouse.')
        if picking.picking_type_code == 'outgoing' and (picking.state != 'assigned' or any(
                m.product_uom.compare(m.quantity, m.product_uom_qty) < 0
                for m in picking.move_ids if m.state not in ('cancel', 'done'))):
            # never drive stock negative silently (review M3): a short delivery waits for the warehouse. A PARTLY
            # available delivery is 'assigned' too (D2), so every move must be fully reserved before it is forced.
            self.message_post(body=self.env._(
                'Transfer %s is not validated automatically: not enough stock is available. '
                'The warehouse validates it when the goods are there.', picking._get_html_link()))
            return self.env._('Not enough stock available: %s',
                              self._nc_shortfall_text(self._nc_picking_shortfalls(picking))
                              or picking.name)
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        picking.with_context(skip_backorder=True, skip_sms=True, nc_stock_automatic=AUTOMATIC).button_validate()
        return None

    def _nc_picking_shortfalls(self, picking):
        """[(product, needed, reserved)] of a delivery that is not fully reserved (product unit)."""
        result = []
        for move in picking.move_ids.filtered(lambda m: m.state not in ('cancel', 'done')):
            if move.product_uom.compare(move.quantity, move.product_uom_qty) < 0:
                uom = move.product_id.uom_id
                result.append((move.product_id, move.product_uom._compute_quantity(move.product_uom_qty, uom),
                               move.product_uom._compute_quantity(move.quantity, uom)))
        return result

    # Stock creation never hooks _post() (engine boundary, FPA §6; only the N09 posting CHECK sits there, and it
    # refuses or records without altering the entries): stock follows the WORKFLOW entry points that post an
    # invoice - action_post, the auto-post cron, the "Post entries" wizard and the reversal wizard.
    # _nc_sync_stock is idempotent, so a document reached twice still gets one transfer.
    def _nc_after_post(self, tolerant=False):
        for inv in self.filtered(
                lambda m: m.state == 'posted' and m.company_id._nc_stock_mode_for(m.move_type) != 'off'):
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
                self.env['ncollection.invoice.stock.event']._nc_log(inv, 'failed', reason=exc.args[0])

    # N09 posting policy: checked on the WORKFLOW entry points that post a direct invoice (action_post, the
    # auto-post cron, the "Post entries" wizard) - the same ones stock follows. _post itself is the accounting engine
    # (FPA §6, guarded by TestEngineBoundary) and is private: no client can call it remotely.
    def action_post(self):
        to_mark = self._nc_check_post_policy()
        res = super().action_post()
        self._nc_mark_advance(to_mark)
        self._nc_after_post()
        return res

    def action_validate_moves_with_confirmation(self):
        # N09 review: the list action "Validate" and the journal dashboard post drafts through the engine directly
        drafts = self.filtered(lambda m: m.state == 'draft')
        to_mark = drafts._nc_check_post_policy()
        res = super().action_validate_moves_with_confirmation()
        drafts._nc_mark_advance(to_mark)
        drafts._nc_after_post()
        return res

    @api.model
    def _autopost_draft_entries(self, batch_size=100):
        candidates = self.search([('state', '=', 'draft'), ('auto_post', '!=', 'no'),
                                  ('date', '<=', fields.Date.context_today(self))])
        held = candidates.filtered(lambda m: m.move_type == 'out_invoice'
                                   and m.company_id.nc_invoice_stock_post_policy == 'block'
                                   and m.company_id.nc_invoice_stock_out_mode != 'off')
        # N09: a scheduled post is nobody's authorisation. Under "Require available stock" a short invoice is held
        # (auto-post switched off, reason on the document) instead of booking COGS unattended; under "Warn" it posts
        # and is recorded as an advance invoice.
        consumed = {}
        held_any = False
        for inv in held:
            short = inv._nc_shortfalls(consumed)
            if short:
                inv.sudo().auto_post = 'no'
                inv.message_post(body=self.env._(
                    'Automatic posting held: the warehouse does not have these goods free.\n%s',
                    inv._nc_shortfall_text(short)))
                held_any = True
        # review M3b: Odoo's cron rolls back a batch when one move fails, which would undo the hold and let the
        # engine post a short invoice unchecked. The hold is committed first (as the cron itself commits per batch).
        if held_any:
            self.env["ir.cron"]._commit_progress()   # Odoo's own cron commit (no progress counted)
        warn = candidates.filtered(lambda m: m.move_type == 'out_invoice' and m.auto_post != 'no'
                                   and m.company_id.nc_invoice_stock_post_policy == 'warn'
                                   and m.company_id.nc_invoice_stock_out_mode != 'off')
        consumed, to_mark = {}, {}
        for inv in warn:
            short = inv._nc_shortfalls(consumed)
            if short:
                to_mark[inv] = inv._nc_shortfall_text(short)
        res = super()._autopost_draft_entries(batch_size=batch_size)
        self._nc_mark_advance({inv: text for inv, text in to_mark.items() if inv.exists()})
        candidates.exists()._nc_after_post(tolerant=True)
        return res

    def _nc_cancel_pending_stock(self):
        for inv in self:
            pending = inv.nc_picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))
            if pending:
                pending.action_cancel()
                for picking in pending:
                    self.env['ncollection.invoice.stock.event']._nc_log(
                        inv, 'cancelled', picking, reason=self.env._('Document reset to draft or cancelled.'))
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
        # r16 review: a re-post is judged afresh; the earlier advance posting stays in the chatter
        self.filtered('nc_stock_advance').sudo().write(
            {'nc_stock_advance': False, 'nc_stock_advance_user_id': False, 'nc_stock_advance_note': False})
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
