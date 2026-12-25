# -*- coding: utf-8 -*-
"""Materials: what the BOQ needs, what was asked for, what the site used.

Odoo's Purchase and Inventory stay the only truth: this module writes requests, creates standard RFQs and standard
transfers, and reads their quantities back. Both applications are OPTIONAL, so they are reached through the registry,
never through a dependency, and every entry point says plainly when one is missing.

COST. A purchase of a stored material is not a project cost; using it is. The RFQ lines of stored products therefore
carry no project analytic, and the consumption transfer (its own operation type, analytic costs on) does. A service or
a consumable bought for the project has no consumption, so its purchase line carries the project."""
from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero

MOVES = [('transfer', 'To site'), ('consume', 'Used'), ('waste', 'Waste'), ('return', 'Back to store')]


class ConstructionMaterialRequest(models.Model):
    _name = 'ncollection.construction.material.request'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Material request'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    contract_id = fields.Many2one('ncollection.construction.contract', string='Owner contract', ondelete='restrict',
                                  domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    date = fields.Date(default=fields.Date.context_today, required=True)
    date_needed = fields.Date(string='Needed on site', default=fields.Date.context_today, required=True)
    requested_by_id = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True, copy=False)
    note = fields.Text()
    line_ids = fields.One2many('ncollection.construction.material.request.line', 'request_id', copy=True)
    purchase_status = fields.Selection([('none', 'Not ordered'), ('partial', 'Partly ordered'), ('ordered', 'Ordered'),
                                        ('received', 'Received')], compute='_compute_purchase_status')

    _nc_report = 'ncollection_construction.report_material_request'

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        for request in requests:
            request.sudo().name = self.env['ir.sequence'].with_company(request.company_id).next_by_code(
                'ncollection.construction.material.request') or '/'
        return requests

    def _compute_purchase_status(self):
        for request in self:
            lines = request.line_ids
            if lines and all(line._reached('received_qty') for line in lines):
                request.purchase_status = 'received'
            elif lines and all(line._reached('ordered_qty') for line in lines):
                request.purchase_status = 'ordered'
            else:
                request.purchase_status = 'partial' if any(line.ordered_qty for line in lines) else 'none'

    def _check_ready(self):
        if not self.line_ids:
            raise UserError(self.env._("Add the materials needed."))

    def _before_cancel(self):
        self.line_ids.invalidate_recordset(['ordered_qty', 'received_qty'])
        if any(line.ordered_qty for line in self.line_ids):
            raise UserError(self.env._("Cancel the purchase orders of this request first."))

    def action_from_plan(self):
        """Fill the draft with what the plan still needs. Running it twice asks for nothing twice: what is open on a
        request, ordered, on site or used is already subtracted."""
        for request in self:
            request._require_editable()
            request.sudo()._lock_project()
            rows = self.env['ncollection.construction.material.plan']._rows(request.project_id, request.contract_id)
            mine = {(line.product_id.id, line.item_id.id) for line in request.line_ids}
            request.line_ids = [Command.create({
                'product_id': row['product'].id, 'item_id': row['item'].id, 'quantity': row['to_request'],
                'uom_id': row['product'].uom_id.id}) for row in rows
                if row['to_request'] > 0 and (row['product'].id, row['item'].id) not in mine]

    def _lock_project(self):
        self.ensure_one()
        contracts = self.project_id.nc_contract_ids
        contracts._construction_lock()

    def action_create_rfq(self):
        """One standard RFQ per vendor, in draft, for what is not ordered yet."""
        self._require_group('procurement')
        self.line_ids.invalidate_recordset(['ordered_qty',
                                            'received_qty'])     # read from Purchase, never from a cache
        if 'purchase.order' not in self.env:
            raise UserError(self.env._("The Purchase application is not installed in this workspace."))
        orders = self.env['purchase.order']
        for request in self:
            request.sudo()._construction_lock()
            if request.state != 'approved':
                raise UserError(self.env._("Approve the request first."))
            lines = request.line_ids.filtered(lambda x: not x._reached('ordered_qty'))
            if not lines:
                raise UserError(self.env._("Everything on this request is already ordered."))
            missing = lines.filtered(lambda x: not x.vendor_id)
            if missing:
                raise UserError(self.env._("Choose a vendor for: %s",
                                           ', '.join(missing.mapped('product_id.display_name'))))
            for vendor, vendor_lines in lines.grouped('vendor_id').items():
                order = orders.with_company(request.company_id).create({
                    'partner_id': vendor.id, 'company_id': request.company_id.id, 'origin': request.name,
                    'user_id': self.env.user.id})
                # the same material asked for two work items is ONE purchase line with two allocations
                for (product, uom), same in vendor_lines.grouped(lambda x: (x.product_id, x.uom_id)).items():
                    stored = 'is_storable' in product._fields and product.is_storable
                    analytic = request.project_id.account_id
                    row = self.env['purchase.order.line'].create({
                        'order_id': order.id, 'product_id': product.id, 'product_uom_id': uom.id,
                        'product_qty': sum(line.quantity - line.ordered_qty for line in same),
                        'date_planned': fields.Datetime.to_datetime(request.date_needed),
                        'analytic_distribution': False if stored or not analytic else {str(analytic.id): 100.0}})
                    self.env['ncollection.construction.material.allocation'].sudo().create([{
                        'request_line_id': line.id, 'purchase_line_ref': row.id,
                        'quantity': line.quantity - line.ordered_qty} for line in same])
                orders |= order
        self.invalidate_recordset(['purchase_status'])
        self.line_ids.invalidate_recordset(['ordered_qty', 'received_qty'])
        return self._open_orders(orders)

    def _open_orders(self, orders):
        action = {'type': 'ir.actions.act_window', 'res_model': 'purchase.order',
                  'name': self.env._('Purchase orders')}
        if len(orders) == 1:
            return {**action, 'view_mode': 'form', 'res_id': orders.id}
        return {**action, 'view_mode': 'list,form', 'domain': [('id', 'in', orders.ids)]}

    def action_open_orders(self):
        self.check_access('read')
        allocations = self.sudo().line_ids.allocation_ids
        if 'purchase.order' not in self.env:
            raise UserError(self.env._("The Purchase application is not installed in this workspace."))
        return self._open_orders(allocations._purchase_lines().order_id.with_env(self.env))

    def _nc_print_kind_label(self):
        return self.env._('Material request')


class ConstructionMaterialRequestLine(models.Model):
    _name = 'ncollection.construction.material.request.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Requested material'
    _document_field = 'request_id'

    request_id = fields.Many2one('ncollection.construction.material.request', required=True, index=True,
                                 ondelete='cascade')
    project_id = fields.Many2one(related='request_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='request_id.company_id', store=True)
    state = fields.Selection(related='request_id.state')
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict')
    name = fields.Char(string='Description')
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item', ondelete='restrict',
                              domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    uom_id = fields.Many2one('uom.uom', string='Unit', compute='_compute_uom', store=True, precompute=True,
                             readonly=False,
                             required=True)
    quantity = fields.Float(digits='Product Unit', required=True, default=1.0)
    vendor_id = fields.Many2one('res.partner')
    allocation_ids = fields.One2many('ncollection.construction.material.allocation', 'request_line_id')
    ordered_qty = fields.Float(string='Ordered', compute='_compute_ordered', compute_sudo=True, digits='Product Unit')
    received_qty = fields.Float(string='Received', compute='_compute_ordered', compute_sudo=True,
                                digits='Product Unit')

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'The quantity must be positive.')

    @api.depends('product_id')
    def _compute_uom(self):
        for line in self:
            line.uom_id = line.product_id.uom_id

    @api.constrains('uom_id', 'product_id', 'item_id')
    def _check_line(self):
        for line in self:
            if not line.uom_id._has_common_reference(line.product_id.uom_id):
                raise ValidationError(self.env._("%s: the unit cannot be converted to the product's unit.",
                                                 line.product_id.display_name))
            if line.item_id and line.item_id.project_id != line.project_id:
                raise ValidationError(self.env._("%s belongs to another project.", line.item_id.display_name))

    def write(self, vals):
        # the buyer picks the vendor after the approval; nothing else changes
        if set(vals) == {'vendor_id'} and not self.env.su and all(line.state == 'approved' for line in self):
            self.request_id._require_group('procurement')
            self.request_id.check_access('read')
            return super(ConstructionMaterialRequestLine, self.sudo()).write(vals)
        return super().write(vals)

    def _compute_ordered(self):
        for line in self:
            line.ordered_qty, line.received_qty = line.allocation_ids._quantities()

    def _reached(self, name):
        self.ensure_one()
        return float_compare(self[name], self.quantity, precision_rounding=self.uom_id.rounding or 0.01) >= 0


class ConstructionMaterialAllocation(models.Model):
    """Which purchase line serves which requested line, and how much of it.

    Survives a split and Odoo's own RFQ merge."""
    _name = 'ncollection.construction.material.allocation'
    _description = 'Purchase allocation'

    request_line_id = fields.Many2one('ncollection.construction.material.request.line', required=True, index=True,
                                      ondelete='restrict')
    project_id = fields.Many2one(related='request_line_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='request_line_id.company_id', store=True)
    purchase_line_ref = fields.Integer(required=True, index=True, readonly=True)
    quantity = fields.Float(digits='Product Unit', required=True, readonly=True, help="In the unit of the request.")

    def _purchase_lines(self):
        if 'purchase.order.line' not in self.env:
            return self.env['ncollection.construction.material.allocation'].browse()
        self._follow_merges()
        return self.env['purchase.order.line'].sudo().browse(set(self.mapped('purchase_line_ref'))).exists()

    def _follow_merges(self):
        """Merging RFQs cancels one and adds its quantity to another that keeps both origins: move the link there."""
        Line = self.env['purchase.order.line'].sudo()
        for allocation in self:
            line = Line.browse(allocation.purchase_line_ref).exists()
            if line and line.order_id.state != 'cancel':
                continue
            product, number = allocation.request_line_id.product_id, allocation.request_line_id.request_id.name
            into = Line.search([('product_id', '=', product.id), ('order_id.state', '!=', 'cancel'),
                                ('order_id.origin', 'like', number),
                                ('order_id.company_id', '=', allocation.company_id.id),
                                *([('order_id.partner_id', '=', line.order_id.partner_id.id)] if line else [])])
            taken = self.sudo().search([('purchase_line_ref', 'in', into.ids),
                                        ('request_line_id', '=',
                                         allocation.request_line_id.id)]).mapped('purchase_line_ref')
            into = into.filtered(lambda x, taken=taken: x.id not in taken)[:1]
            if into and number in [o.strip() for o in (into.order_id.origin or '').split(',')]:
                allocation.sudo().purchase_line_ref = into.id

    def _quantities(self):
        """(ordered, received) in the request's unit. A purchase line shared by several requests is received in the
        order the requests were allocated."""
        if not self or 'purchase.order.line' not in self.env:
            return 0.0, 0.0
        self._purchase_lines()
        ordered = received = 0.0
        for allocation in self:
            line = self.env['purchase.order.line'].sudo().browse(allocation.purchase_line_ref).exists()
            if not line or line.order_id.state == 'cancel':
                continue
            unit = allocation.request_line_id.uom_id
            shares = self.sudo().search([('purchase_line_ref', '=', line.id)], order='id')
            total = line.product_uom_id._compute_quantity(line.product_qty, unit, round=False)
            got = line.product_uom_id._compute_quantity(line.qty_received, unit, round=False)
            for share in shares:
                need = share.request_line_id.uom_id._compute_quantity(share.quantity, unit, round=False)
                mine, mine_got = min(need, total), min(need, got)
                if share == allocation:
                    ordered += mine
                    received += mine_got
                total, got = total - mine, got - mine_got
        return ordered, received


class ConstructionMaterialMove(models.Model):
    _name = 'ncollection.construction.material.move'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Material issue'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    kind = fields.Selection(MOVES, required=True, default='transfer')
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    subcontract_id = fields.Many2one(
        'ncollection.construction.contract', string='Issued to subcontractor', ondelete='restrict',
        domain="[('project_id', '=', project_id), ('direction', '=', 'subcontract'), ('state', '=', 'approved')]")
    date = fields.Date(default=fields.Date.context_today, required=True)
    line_ids = fields.One2many('ncollection.construction.material.move.line', 'move_id', copy=True)
    note = fields.Text()
    picking_ref = fields.Integer(string='Transfer', readonly=True, copy=False)
    picking_name = fields.Char(string='Stock transfer', compute='_compute_picking_name', compute_sudo=True)

    _picking_unique = models.UniqueIndex('(picking_ref) WHERE picking_ref > 0', 'This transfer is already linked.')
    _nc_report = 'ncollection_construction.report_material_move'

    def _compute_picking_name(self):
        for move in self:
            picking = self.env['stock.picking'].browse(move.picking_ref).exists() \
                if move.picking_ref and 'stock.picking' in self.env else False
            move.picking_name = picking.name if picking else False

    @api.model_create_multi
    def create(self, vals_list):
        moves = super().create(vals_list)
        for move in moves:
            move.sudo().name = self.env['ir.sequence'].with_company(move.company_id).next_by_code(
                'ncollection.construction.material.move') or '/'
        return moves

    def _check_ready(self):
        if not self._app_open('stock.picking'):
            raise UserError(self.env._("The Inventory application is not installed in this workspace."))
        if not self.line_ids:
            raise UserError(self.env._("Add the materials."))

    def _locations(self):
        """(from, to) of this kind of movement. Moving to the site keeps the stock ours; using it does not."""
        store = self.env['stock.warehouse'].search([('company_id', '=', self.company_id.id)], limit=1).lot_stock_id
        site = self.project_id._nc_site_location()
        if self.kind in ('consume', 'waste'):
            return site, self.company_id._nc_consumption_location(self.date)
        return (store, site) if self.kind == 'transfer' else (site, store)

    def _before_approved(self):
        self._check_ready()
        self.project_id.nc_contract_ids._construction_lock()
        source, target = self._locations()
        Quant = self.env['stock.quant']
        for product, lines in self.line_ids.grouped('product_id').items():
            if not product.is_storable:
                raise UserError(self.env._("%s is not a stored product.", product.display_name))
            asked = sum(x.uom_id._compute_quantity(x.quantity, product.uom_id, round=False) for x in lines)
            available = Quant._get_available_quantity(product, source)
            if float_compare(asked, available, precision_rounding=product.uom_id.rounding) > 0:
                raise UserError(self.env._(
                    "%(product)s: %(available)s available at %(place)s, %(asked)s asked.",
                    product=product.display_name,
                    available=available, place=source.display_name, asked=asked))
        spends = self.kind in ('consume', 'waste')
        operation = self.company_id._nc_site_operation_type(spends)
        picking = self.env['stock.picking'].with_company(self.company_id).create({
            'picking_type_id': operation.id, 'location_id': source.id, 'location_dest_id': target.id,
            'origin': self.name, 'company_id': self.company_id.id,
            'scheduled_date': fields.Datetime.to_datetime(self.date),
            **({'project_id': self.project_id.id} if spends and 'project_id' in self.env['stock.picking']._fields
               else {}),
            'move_ids': [Command.create({
                'product_id': line.product_id.id, 'product_uom': line.uom_id.id, 'product_uom_qty': line.quantity,
                'location_id': source.id, 'location_dest_id': target.id, 'company_id': self.company_id.id})
                for line in self.line_ids]})
        picking.action_confirm()
        picking.action_assign()
        for move in picking.move_ids:
            if float_compare(move.quantity, move.product_uom_qty, precision_rounding=move.product_uom.rounding) < 0:
                raise UserError(self.env._(
                    "%s could not be reserved in full. Lots or serial numbers are moved in Inventory.",
                    move.product_id.display_name))
            move.picked = True
        picking.with_context(skip_backorder=True, skip_sms=True).button_validate()
        if picking.state != 'done':
            raise UserError(self.env._("Inventory did not complete the transfer. Check its settings."))
        self.picking_ref = picking.id
        moves = list(picking.move_ids)
        for line in self.line_ids:      # stock may merge equal lines: take each line's share of the product's value
            same = [m for m in moves if m.product_id == line.product_id]
            quantity = sum(m.product_uom._compute_quantity(m.quantity, line.product_id.uom_id,
                                                           round=False) for m in same)
            mine = line.uom_id._compute_quantity(line.quantity, line.product_id.uom_id, round=False)
            value = sum(abs(m.value) for m in same) if 'value' in self.env['stock.move']._fields else 0.0
            line.value = value * mine / quantity if spends and quantity else 0.0

    def _before_cancel(self):
        if self.state == 'approved':
            raise UserError(self.env._(
                "The stock already moved. Record a movement in the opposite direction, or return the "
                "transfer in Inventory."))

    def action_open_picking(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'stock.picking', 'res_id': self.picking_ref,
                'view_mode': 'form'}

    def _nc_print_kind_label(self):
        return self.env._('Material issue')


class ConstructionMaterialMoveLine(models.Model):
    _name = 'ncollection.construction.material.move.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Issued material'
    _document_field = 'move_id'
    _rec_name = 'product_id'

    move_id = fields.Many2one('ncollection.construction.material.move', required=True, index=True, ondelete='cascade')
    project_id = fields.Many2one(related='move_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='move_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    move_state = fields.Selection(related='move_id.state', store=True)
    kind = fields.Selection(related='move_id.kind', store=True)
    subcontract_id = fields.Many2one(related='move_id.subcontract_id', store=True)
    date = fields.Date(related='move_id.date', store=True)
    product_id = fields.Many2one('product.product', required=True, ondelete='restrict')
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item', index=True, ondelete='restrict',
                              domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    uom_id = fields.Many2one('uom.uom', string='Unit', compute='_compute_uom', store=True, precompute=True,
                             readonly=False,
                             required=True)
    quantity = fields.Float(digits='Product Unit', required=True, default=1.0)
    value = fields.Monetary(readonly=True, copy=False, groups='ncollection_construction.group_cost')

    _quantity_positive = models.Constraint('CHECK(quantity > 0)', 'The quantity must be positive.')

    @api.depends('product_id')
    def _compute_uom(self):
        for line in self:
            line.uom_id = line.product_id.uom_id

    @api.constrains('uom_id', 'product_id', 'item_id')
    def _check_line(self):
        for line in self:
            if not line.uom_id._has_common_reference(line.product_id.uom_id):
                raise ValidationError(self.env._("%s: the unit cannot be converted to the product's unit.",
                                                 line.product_id.display_name))
            if line.item_id and line.item_id.project_id != line.project_id:
                raise ValidationError(self.env._("%s belongs to another project.", line.item_id.display_name))

    def _returned_shares(self):
        """{line: the share Inventory took back}: a transfer returned there never happened here."""
        shares = dict.fromkeys(self, 0.0)
        if 'stock.picking' not in self.env:
            return shares
        for document, lines in self.sudo().grouped('move_id').items():
            moves = self.env['stock.picking'].sudo().browse(document.picking_ref or 0).exists().move_ids
            returns = moves.returned_move_ids.filtered(lambda m: m.state == 'done')
            for product, same in lines.grouped('product_id').items() if returns else ():
                def total(stock_moves, product=product):
                    return sum(m.product_uom._compute_quantity(m.quantity, product.uom_id, round=False)
                               for m in stock_moves if m.product_id == product)
                moved = total(moves)
                shares.update(dict.fromkeys(self & same, min(total(returns) / moved, 1.0) if moved else 0.0))
        return shares


class ConstructionMaterialPlan(models.AbstractModel):
    """The purchasing BOQ: planned, used, on site, coming and asked for, per material and work item."""
    _name = 'ncollection.construction.material.plan'
    _description = 'Purchasing plan'

    @api.model
    def _rows(self, project, contract=None):
        """to_request = plan - used - on site - ordered not received - open requests, item by item. Stock on site that
        nobody assigned to an item is handed out in item order, and never nets one item's surplus against another's
        shortage without saying so (``surplus`` and ``shortage`` are separate figures)."""
        project = project.sudo()
        contracts = contract.sudo() if contract else project.nc_contract_ids.filtered(
            lambda c: c.direction == 'owner' and c._is_live())
        rows = {}

        def row(product, item):
            return rows.setdefault((product, item), {
                'product': product, 'item': item, 'planned': 0.0, 'used': 0.0, 'site': 0.0, 'ordered': 0.0,
                'received': 0.0, 'asked': 0.0})
        for line in contracts.boq_id.line_ids.filtered(lambda x: x.kind == 'item'):
            for resource in line.resource_ids.filtered(lambda r: r.kind == 'material' and r.product_id):
                needed = resource.uom_id._compute_quantity(resource._needed_qty(), resource.product_id.uom_id,
                                                           round=False)
                row(resource.product_id, line.item_id)['planned'] += needed
        lines = self.env['ncollection.construction.material.move.line'].sudo().search(
            [('project_id', '=', project.id), ('move_state', '=', 'approved')])
        back = lines._returned_shares()
        for line in lines:
            quantity = line.uom_id._compute_quantity(line.quantity, line.product_id.uom_id, round=False) \
                * (1.0 - back[line])
            entry = row(line.product_id, line.item_id)
            if line.kind in ('consume', 'waste'):
                entry['used'] += quantity
            entry['site'] += quantity if line.kind == 'transfer' else -quantity
        asked = self.env['ncollection.construction.material.request.line'].sudo().search(
            [('project_id', '=', project.id), ('request_id.state', 'in', ('submitted', 'approved'))])
        for line in asked:
            entry, unit = row(line.product_id, line.item_id), line.product_id.uom_id

            def own(quantity, line=line, unit=unit):
                return line.uom_id._compute_quantity(quantity, unit, round=False)
            entry['ordered'] += own(line.ordered_qty)
            entry['received'] += own(line.received_qty)
            entry['asked'] += own(max(line.quantity - line.ordered_qty, 0.0))
        result = []
        for entry in rows.values():
            digits = entry['product'].uom_id.rounding
            # received for this item and neither moved to the site nor used is still in the store, reserved for it
            moved = entry['used'] + entry['site']
            store = max(entry['received'] - moved, 0.0)
            entry['available'] = max(entry['site'], 0.0) + store
            entry['inbound'] = entry['ordered'] - entry['received']
            cover = entry['used'] + entry['available'] + entry['inbound']
            # a closed contract keeps its plan on the report, and nothing more is bought for it
            closed = entry['item'].contract_id.state == 'closed'
            entry['to_request'] = 0.0 if closed else max(entry['planned'] - cover - entry['asked'], 0.0)
            entry['surplus'] = max(cover - entry['planned'], 0.0)
            entry['shortage'] = max(entry['planned'] - cover, 0.0)
            for name in ('to_request', 'surplus', 'shortage'):
                if float_is_zero(entry[name], precision_rounding=digits):
                    entry[name] = 0.0
            result.append(entry)
        return sorted(result, key=lambda e: (e['item'].code or '', e['product'].display_name))


class ProjectStore(models.Model):
    _inherit = 'project.project'

    def _nc_site_location(self):
        """The site's own stock location, made the first time material moves to the site."""
        self.ensure_one()
        Location = self.env['stock.location'].sudo()
        place = Location.browse(self.nc_site_location_ref).exists() if self.nc_site_location_ref else Location
        if not place:
            warehouse = self.env['stock.warehouse'].sudo().search([('company_id', '=', self.company_id.id)], limit=1)
            place = Location.create({
                'name': self.env._("Site %s", self.nc_code or self.name), 'usage': 'internal',
                'location_id': warehouse.view_location_id.id, 'company_id': self.company_id.id})
            self.sudo().nc_site_location_ref = place.id
        return place


class CompanyStore(models.Model):
    _inherit = 'res.company'

    def _nc_consumption_location(self, date):
        """Where used material goes. Its counterpart account is the policy's, for products valued in real time."""
        self.ensure_one()
        Location = self.env['stock.location'].sudo()
        place = Location.browse(self.nc_construction_consumption_ref).exists() \
            if self.nc_construction_consumption_ref else Location
        if not place:
            place = Location.create({'name': self.env._("Used on construction sites"), 'usage': 'production',
                                     'company_id': self.id})
            self.sudo().nc_construction_consumption_ref = place.id
        if 'valuation_account_id' in Location._fields:
            policy = self.env['ncollection.construction.policy']._for(self, date, 'material_cost_account_id')
            if place.valuation_account_id != policy.material_cost_account_id:
                place.valuation_account_id = policy.material_cost_account_id
        return place

    def _nc_site_operation_type(self, spends):
        self.ensure_one()
        Type = self.env['stock.picking.type'].sudo()
        code = 'NCS' if spends else 'NCT'
        found = Type.search([('company_id', '=', self.id), ('sequence_code', '=', code)], limit=1)
        if not found:
            warehouse = self.env['stock.warehouse'].sudo().search([('company_id', '=', self.id)], limit=1)
            found = Type.create({
                'name': self.env._("Site use") if spends else self.env._("Site transfer"),
                'code': 'outgoing' if spends else 'internal',
                'sequence_code': code, 'warehouse_id': warehouse.id, 'company_id': self.id,
                'default_location_src_id': warehouse.lot_stock_id.id,
                'default_location_dest_id': warehouse.lot_stock_id.id,
                **({'analytic_costs': spends} if 'analytic_costs' in Type._fields else {})})
        return found
