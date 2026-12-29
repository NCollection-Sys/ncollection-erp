# -*- coding: utf-8 -*-
"""A variation order: additions, omissions, new prices, new items, more days.

Approving it writes a NEW BOQ revision from the one in force plus the approved differences, once: the revision is
created in the same transaction that approves, under the contract's lock, and an approved variation cannot be approved
again. The signed amount and every earlier revision stay as they were. A new price counts from the effective date;
work already certified keeps its price, and a retroactive difference is an adjustment line on a certificate."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .contract import qty_gt, qty_zero


class ConstructionVariation(models.Model):
    _name = 'ncollection.construction.variation'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Variation order'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    title = fields.Char(string='Subject', required=True)
    contract_id = fields.Many2one('ncollection.construction.contract', required=True, index=True, ondelete='restrict',
                                  domain=[('state', '=', 'approved')])
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='contract_id.currency_id')
    date = fields.Date(string='Requested on', default=fields.Date.context_today, required=True)
    effective_date = fields.Date(required=True, default=fields.Date.context_today,
                                 help="New prices apply to certificates from this date on.")
    origin = fields.Selection([('owner', 'Owner'), ('consultant', 'Consultant'), ('contractor', 'Contractor'),
                               ('site', 'Site condition')], string='Requested by', default='owner', required=True)
    consultant_reference = fields.Char(string='Consultant decision')
    reason = fields.Text()
    from_portal = fields.Boolean(string='Sent from the portal', readonly=True, copy=False)
    extension_days = fields.Integer(string='Days added')
    line_ids = fields.One2many('ncollection.construction.variation.line', 'variation_id', copy=True)
    amount_delta = fields.Monetary(string='Effect on value', compute='_compute_effect', store=True,
                                   groups='ncollection_construction.group_price')
    cost_delta = fields.Monetary(string='Effect on cost', compute='_compute_effect', store=True,
                                 groups='ncollection_construction.group_estimate')
    margin_delta = fields.Monetary(string='Effect on margin', compute='_compute_effect', store=True,
                                   groups='ncollection_construction.group_estimate')
    boq_id = fields.Many2one('ncollection.construction.boq', string='Resulting BOQ', readonly=True, copy=False)
    document_ids = fields.Many2many('ir.attachment', string='Supporting documents', copy=False,
                                    help="The consultant's decision and its tables.")

    _nc_report = 'ncollection_construction.report_variation'

    @api.depends('line_ids.amount_delta', 'line_ids.cost_delta')
    def _compute_effect(self):
        for variation in self:
            variation.amount_delta = sum(variation.line_ids.mapped('amount_delta'))
            variation.cost_delta = sum(variation.line_ids.mapped('cost_delta'))
            variation.margin_delta = variation.amount_delta - variation.cost_delta

    @api.model_create_multi
    def create(self, vals_list):
        variations = super().create(vals_list)
        for variation in variations:
            variation.sudo().name = self.env['ir.sequence'].with_company(variation.company_id).next_by_code(
                'ncollection.construction.variation') or '/'
        return variations

    def _approval_amount(self):
        return self.currency_id._convert(self.sudo().amount_delta, self.company_id.currency_id, self.company_id,
                                         self.date)

    def _check_ready(self):
        self.contract_id._require_open()
        if not self.line_ids and not self.extension_days:
            raise UserError(self.env._("The variation changes nothing."))

    def _before_approved(self):
        contract = self.contract_id
        contract._construction_lock()
        self._check_ready()
        if self.boq_id:
            raise UserError(self.env._("This variation was already applied."))
        current = contract.boq_id
        if self.effective_date < current.effective_date:
            raise UserError(self.env._(
                "The BOQ in force starts on %s, so a variation cannot take effect before it.", current.effective_date))
        steps = self._approval_steps()
        self.line_ids._compute_effect()      # with today's certified quantities, under the lock
        self._compute_effect()
        if self._approval_steps() != steps:
            raise UserError(self.env._(
                "The value changed since this was sent. Reject it and send it again."))
        if self.line_ids:
            new = self.env['ncollection.construction.boq'].create({
                'name': self.env._("%(boq)s, after %(variation)s", boq=contract.title, variation=self.name),
                'contract_id': contract.id, 'revision': max(contract.boq_ids.mapped('revision')) + 1})
            current._copy_lines_to(new, keep_items=True)
            for change in self.line_ids:
                change._apply_to(new)
            new._put_in_force(self.effective_date)
            self.boq_id = new
        if self.extension_days and contract.date_end:
            contract.date_end = fields.Date.add(contract.date_end, days=self.extension_days)

    def _before_cancel(self):
        if self.state == 'approved':
            raise UserError(self.env._("An approved variation is undone by another variation."))

    def _nc_print_kind_label(self):
        return self.env._('Variation order')


class ConstructionVariationLine(models.Model):
    _name = 'ncollection.construction.variation.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Variation line'
    _document_field = 'variation_id'

    variation_id = fields.Many2one('ncollection.construction.variation', required=True, index=True, ondelete='cascade')
    contract_id = fields.Many2one(related='variation_id.contract_id', store=True, index=True)
    project_id = fields.Many2one(related='variation_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='variation_id.company_id', store=True)
    currency_id = fields.Many2one(related='variation_id.currency_id')
    kind = fields.Selection([('change', 'Change an item'), ('new', 'New item')], default='change', required=True)
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item', ondelete='restrict',
                              domain="[('contract_id', '=', contract_id)]")
    code = fields.Char(string='New code')
    name = fields.Char(string='Description')
    uom_id = fields.Many2one('uom.uom', string='Unit')
    source_item_id = fields.Many2one('ncollection.construction.boq.item', string='Owner item',
                                     domain="[('contract_id.direction', '=', 'owner'), "
                                            "('project_id', '=', project_id)]")
    quantity_delta = fields.Float(string='Quantity change', digits='Product Unit', help="Negative for an omission.")
    change_price = fields.Boolean(string='New price')
    unit_price = fields.Float(string='Price', digits='Product Price', groups='ncollection_construction.group_price')
    unit_cost = fields.Float(string='Cost', digits='Product Price', groups='ncollection_construction.group_estimate',
                             help="Empty: the item's current cost.")
    before_qty = fields.Float(string='Quantity before', compute='_compute_change', digits='Product Unit')
    after_qty = fields.Float(string='Quantity after', compute='_compute_change', digits='Product Unit')
    change_type = fields.Selection([('new', 'New item'), ('increase', 'Increase'), ('decrease', 'Decrease'),
                                    ('omission', 'Omission'), ('rate', 'New price')], string='Type of change',
                                   compute='_compute_change')
    amount_delta = fields.Monetary(string='Value', compute='_compute_effect', store=True,
                                   groups='ncollection_construction.group_price')
    cost_delta = fields.Monetary(string='Cost effect', compute='_compute_effect', store=True,
                                 groups='ncollection_construction.group_estimate')

    @api.depends('kind', 'item_id', 'quantity_delta', 'change_price', 'unit_price', 'unit_cost')
    def _compute_effect(self):
        for line in self:
            now, rounding = line.item_id.current_line_id, line.currency_id or self.env.company.currency_id
            price = line.unit_price if line.kind == 'new' or line.change_price else now.unit_price
            cost = line.unit_cost or now.unit_cost
            # a new price is worth something only on the work still to certify; what was certified keeps its price
            certified = line.item_id.certified_qty if line.kind == 'change' and line.change_price else 0.0
            open_qty = now.quantity - certified
            line.amount_delta = rounding.round(line.quantity_delta * price) \
                + rounding.round(open_qty * (price - now.unit_price))
            line.cost_delta = rounding.round((now.quantity + line.quantity_delta) * cost
                                             - now.quantity * now.unit_cost)

    @api.depends('kind', 'item_id', 'quantity_delta', 'change_price', 'variation_id.state', 'variation_id.boq_id')
    def _compute_change(self):
        for line in self:
            boq = line.variation_id.sudo().boq_id       # once applied, the BOQ it made says what came out
            if line.kind == 'new':
                line.before_qty, line.after_qty = 0.0, line.quantity_delta
            elif boq:
                same = boq.line_ids.filtered(lambda x, i=line.item_id: x.item_id == i)
                line.after_qty = sum(same.mapped('quantity'))
                line.before_qty = line.after_qty - line.quantity_delta
            else:
                line.before_qty = line.item_id.planned_qty
                line.after_qty = line.before_qty + line.quantity_delta
            unit = line.item_id.uom_id
            if line.kind == 'new':
                line.change_type = 'new'
            elif not line.item_id or qty_zero(unit, line.quantity_delta):
                line.change_type = 'rate' if line.change_price else False
            elif line.quantity_delta > 0:
                line.change_type = 'increase'
            else:
                line.change_type = 'decrease' if qty_gt(unit, line.after_qty, 0.0) else 'omission'

    @api.constrains('kind', 'item_id', 'code', 'uom_id', 'quantity_delta', 'variation_id')
    def _check_line(self):
        for line in self:
            if line.kind == 'change':
                if not line.item_id:
                    raise ValidationError(self.env._("Choose the item that changes."))
                if line.item_id.contract_id != line.variation_id.contract_id:
                    raise ValidationError(self.env._("The work item belongs to another contract."))
            elif not (line.code and line.name and line.uom_id and line.quantity_delta > 0):
                raise ValidationError(self.env._("A new item needs a code, a description, a unit and a quantity."))

    def _apply_to(self, boq):
        self.ensure_one()
        if self.kind == 'new':
            boq.line_ids.create({
                'boq_id': boq.id, 'kind': 'item', 'code': self.code, 'name': self.name, 'uom_id': self.uom_id.id,
                'quantity': self.quantity_delta, 'manual_price': self.unit_price, 'manual_cost': self.unit_cost,
                'source_item_id': self.source_item_id.id,
                'sequence': max(boq.line_ids.mapped('sequence') or [0]) + 10})
            return
        row = boq.line_ids.filtered(lambda x: x.item_id == self.item_id)
        quantity = row.quantity + self.quantity_delta
        if qty_gt(row.uom_id, 0.0, quantity) or qty_gt(row.uom_id, self.item_id.certified_qty, quantity):
            raise UserError(self.env._(
                "%(item)s: %(done)s is already certified, so the quantity cannot go down to %(new)s.",
                item=self.item_id.display_name, done=self.item_id.certified_qty, new=quantity))
        given = sum(share.uom_id._compute_quantity(share.planned_qty, row.uom_id, round=False)
                    for share in self.item_id.share_item_ids if share.contract_id._is_live())
        if self.quantity_delta < 0 and qty_gt(row.uom_id, given, quantity):
            raise UserError(self.env._("%s: change the subcontracts first, they hold more than that.",
                                       self.item_id.display_name))
        values = {'quantity': quantity}
        if self.change_price:
            values.update(pricing='manual', manual_price=self.unit_price)
        if self.unit_cost:
            row.resource_ids.unlink()
            values['manual_cost'] = self.unit_cost
        row.write(values)
