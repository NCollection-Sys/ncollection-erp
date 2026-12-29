# -*- coding: utf-8 -*-
"""Bill of quantities.

* ``boq``       one revision of a contract's BOQ (or a template). Approved = frozen; a change is the next revision.
* ``boq.line``  a row of that revision: main title, sub title or work item, with quantity, price and cost.
* ``boq.item``  the work item ITSELF, the same record through every revision. Measurements, certificates, subcontract
                shares, requests and costs all point here, which is what keeps a quantity from being counted twice.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round

from .contract import qty_gt, qty_zero

KINDS = [('main', 'Main title'), ('sub', 'Sub title'), ('item', 'Work item')]
RESOURCES = [('material', 'Material'), ('labor', 'Labour'), ('equipment', 'Equipment'), ('subcontract', 'Subcontract'),
             ('transport', 'Transport'), ('indirect', 'Indirect')]


class ConstructionBoq(models.Model):
    _name = 'ncollection.construction.boq'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Bill of quantities'
    _order = 'contract_id, revision desc, id desc'

    name = fields.Char(required=True)
    is_template = fields.Boolean(index=True)
    contract_id = fields.Many2one('ncollection.construction.contract', index=True, ondelete='restrict')
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    # one compute per field: Odoo skips a compute shared with a field that was given a value
    company_id = fields.Many2one('res.company', compute='_compute_company', store=True, precompute=True)
    currency_id = fields.Many2one('res.currency', compute='_compute_currency', store=True, readonly=False,
                                  precompute=True)
    direction = fields.Selection(related='contract_id.direction')
    revision = fields.Integer(readonly=True, copy=False, default=0)
    effective_date = fields.Date(readonly=True, copy=False)
    in_force = fields.Boolean(compute='_compute_in_force')
    line_ids = fields.One2many('ncollection.construction.boq.line', 'boq_id', string='Lines', copy=False)
    amount_total = fields.Monetary(string='Value', compute='_compute_totals', store=True,
                                   groups='ncollection_construction.group_price')
    cost_total = fields.Monetary(string='Estimated cost', compute='_compute_totals', store=True,
                                 groups='ncollection_construction.group_estimate')
    margin = fields.Monetary(compute='_compute_totals', store=True, groups='ncollection_construction.group_estimate')
    note = fields.Text()

    _revision_unique = models.UniqueIndex('(contract_id, revision) WHERE contract_id IS NOT NULL',
                                          'This BOQ revision already exists.')
    _nc_report = 'ncollection_construction.report_boq'

    @api.depends('contract_id.company_id')
    def _compute_company(self):
        for boq in self:
            boq.company_id = boq.contract_id.company_id or boq.company_id or self.env.company

    @api.depends('contract_id.currency_id', 'company_id')
    def _compute_currency(self):
        for boq in self:
            boq.currency_id = boq.contract_id.currency_id or boq.currency_id or boq.company_id.currency_id

    @api.depends('contract_id.boq_id')
    def _compute_in_force(self):
        for boq in self:
            boq.in_force = boq == boq.contract_id.boq_id and bool(boq.contract_id)

    @api.depends('line_ids.amount', 'line_ids.cost', 'line_ids.kind')
    def _compute_totals(self):
        for boq in self:
            items = boq.line_ids.filtered(lambda x: x.kind == 'item')   # titles only repeat what is below them
            boq.amount_total = sum(items.mapped('amount'))
            boq.cost_total = sum(items.mapped('cost'))
            boq.margin = boq.amount_total - boq.cost_total

    @api.constrains('contract_id', 'is_template', 'currency_id')
    def _check_template(self):
        for boq in self:
            if boq.contract_id and boq.currency_id != boq.contract_id.currency_id:
                raise ValidationError(self.env._("The BOQ is in the currency of its contract."))
            if boq.is_template and boq.contract_id:
                raise ValidationError(self.env._("A template does not belong to a contract."))

    @api.model_create_multi
    def create(self, vals_list):
        boqs = super().create(vals_list)
        if not self.env.su:
            for boq in boqs.filtered('contract_id'):
                boq.contract_id.check_access('write')
                if len(boq.contract_id.sudo().boq_ids) > 1:
                    raise UserError(self.env._("A signed BOQ changes through a variation."))
                boq.contract_id._require_editable()
        return boqs

    def _require_editable(self):
        # the first BOQ is reviewed with its contract
        self.contract_id._require_editable()
        return super()._require_editable()

    def action_submit(self):
        if self.contract_id:
            raise UserError(self.env._("The BOQ is reviewed with its contract."))
        return super().action_submit()

    def _approval_amount(self):
        return self.amount_total

    def _check_ready(self):
        self._check_lines()

    def _check_lines(self):
        """A BOQ that can be signed: every item has a code, a unit and a positive quantity."""
        self.ensure_one()
        for line in self.line_ids.filtered(lambda x: x.kind == 'item'):
            if not line.uom_id or line.quantity <= 0:
                raise UserError(self.env._("%s needs a unit and a quantity.", line.display_name))
        self._check_allocation()

    def _check_allocation(self):
        """Subcontracts may not hand out more of an owner item than the owner contract holds."""
        for line in self.line_ids.filtered(lambda x: x.kind == 'item' and x.source_item_id):
            owner_item = line.source_item_id
            owner_item.contract_id._construction_lock()
            given = 0.0
            for item in owner_item.share_item_ids.filtered(
                    lambda i: i.contract_id.state not in ('cancelled', 'rejected')
                    and (i.contract_id._is_live() or i.contract_id == self.contract_id)):
                row = line if item.contract_id == self.contract_id else item.current_line_id
                given += row.uom_id._compute_quantity(row.quantity, owner_item.uom_id, round=False)
            if qty_gt(owner_item.uom_id, given, owner_item.planned_qty):
                raise UserError(self.env._(
                    "%(item)s: subcontracts would hold %(given)s of %(total)s. An approved variation is needed first.",
                    item=owner_item.display_name, given=given, total=owner_item.planned_qty))

    def _put_in_force(self, date):
        self.ensure_one()
        self.line_ids._ensure_items()
        self._check_allocation()
        self.write({'state': 'approved', 'effective_date': date})
        self.contract_id.boq_id = self
        self.line_ids.filtered(lambda x: x.kind == 'item').item_id._refresh_current()

    # ------------------------------------------------------------------ copies
    def _copy_lines_to(self, target, keep_items):
        """Copy the tree (parents first) into ``target``; ``keep_items``: same work items, as a new revision does."""
        mapping = {}
        Line = self.env['ncollection.construction.boq.line']
        for line in self.line_ids.sorted(lambda x: (x.parent_path or '').count('/')):
            values = {'boq_id': target.id, 'parent_id': mapping.get(line.parent_id.id), 'kind': line.kind,
                      'sequence': line.sequence, 'code': line.code, 'name': line.name, 'uom_id': line.uom_id.id,
                      'quantity': line.quantity, 'pricing': line.pricing, 'pricing_percent': line.pricing_percent,
                      'manual_price': line.unit_price, 'manual_cost': line.manual_cost, 'weight': line.weight,
                      'date_start': line.date_start, 'date_end': line.date_end,
                      'task_id': line.task_id.id if keep_items else False,
                      'item_id': line.item_id.id if keep_items else False,
                      'source_item_id': line.source_item_id.id if keep_items else False,
                      'resource_ids': [(0, 0, r._copy_values()) for r in line.resource_ids]}
            mapping[line.id] = Line.create(values).id
        return mapping

    def action_use_template(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'res_model': 'ncollection.construction.template.wizard',
                'view_mode': 'form', 'target': 'new', 'name': self.env._('Copy from a template'),
                'context': {'default_boq_id': self.id}}

    def action_save_template(self):
        self.ensure_one()
        self.check_access('read')
        self.browse().check_access('create')
        # prices and rate analysis are copied whatever the copier may see of them
        template = self.sudo().create({
            'name': self.env._("%s (template)", self.name), 'is_template': True, 'company_id': self.company_id.id,
            'currency_id': self.currency_id.id})
        self.sudo()._copy_lines_to(template, keep_items=False)
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': template.id, 'view_mode': 'form'}

    def _nc_print_kind_label(self):
        return self.env._('BOQ')


class ConstructionBoqItem(models.Model):
    _name = 'ncollection.construction.boq.item'
    _description = 'Work item'
    _order = 'contract_id, code, id'
    _rec_names_search = ['code', 'name']

    contract_id = fields.Many2one('ncollection.construction.contract', required=True, index=True, ondelete='restrict',
                                  readonly=True)
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='contract_id.currency_id')
    direction = fields.Selection(related='contract_id.direction', store=True)
    code = fields.Char(required=True, readonly=True, index=True)
    name = fields.Char(required=True, readonly=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', required=True, readonly=True)
    source_item_id = fields.Many2one('ncollection.construction.boq.item', string='Owner item', readonly=True,
                                     index=True,
                                     ondelete='restrict')
    measurement_line_ids = fields.One2many('ncollection.construction.measurement.line', 'item_id')
    certificate_line_ids = fields.One2many('ncollection.construction.certificate.line', 'item_id')
    share_item_ids = fields.One2many('ncollection.construction.boq.item', 'source_item_id',
                                     string='Subcontract shares')
    current_line_id = fields.Many2one('ncollection.construction.boq.line', readonly=True)
    planned_qty = fields.Float(string='Contract quantity', digits='Product Unit', readonly=True)
    unit_price = fields.Float(related='current_line_id.unit_price', groups='ncollection_construction.group_price')

    measured_qty = fields.Float(string='Executed', compute='_compute_quantities', digits='Product Unit')
    accepted_qty = fields.Float(string='Accepted', compute='_compute_quantities', digits='Product Unit')
    review_qty = fields.Float(string='In review', compute='_compute_quantities', digits='Product Unit')
    certified_qty = fields.Float(string='Certified', compute='_compute_quantities', digits='Product Unit')
    available_qty = fields.Float(string='To certify', compute='_compute_quantities', digits='Product Unit',
                                 help="Accepted and not certified yet.")
    remaining_qty = fields.Float(string='Remaining', compute='_compute_quantities', digits='Product Unit')

    _code_unique = models.Constraint('unique(contract_id, code)', 'This item code is already used in the contract.')

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for item in self:
            item.display_name = '%s %s' % (item.code, item.name)

    @api.depends('measurement_line_ids.quantity', 'measurement_line_ids.accepted_qty',
                 'measurement_line_ids.measurement_id.state',
                 'source_item_id.measurement_line_ids.quantity', 'source_item_id.measurement_line_ids.accepted_qty',
                 'source_item_id.measurement_line_ids.measurement_id.state',
                 'source_item_id.measurement_line_ids.subcontract_id',
                 'certificate_line_ids.quantity', 'certificate_line_ids.certificate_id.state', 'planned_qty')
    def _compute_quantities(self):
        """Read from the documents each time: there is no second running balance that could disagree with them."""
        Measure = self.env['ncollection.construction.measurement.line'].sudo()
        Certified = self.env['ncollection.construction.certificate.line'].sudo()
        items = self.sudo()

        def grouped(domain, field):
            return {(item.id, sub.id): total for item, sub, total in Measure._read_group(
                domain + [('item_id', 'in', (items | items.source_item_id).ids)], ['item_id', 'subcontract_id'],
                [field + ':sum'])}
        accepted = grouped([('measurement_id.state', '=', 'approved')], 'accepted_qty')
        waiting = grouped([('measurement_id.state', 'in', ('draft', 'submitted'))], 'quantity')
        raw = grouped([('measurement_id.state', '=', 'approved')], 'quantity')
        done = {item.id: total for item, total in Certified._read_group(
            [('item_id', 'in', items.ids), ('certificate_id.state', '=', 'approved'), ('is_adjustment', '=', False)],
            ['item_id'], ['quantity:sum'])}

        def per_item(data):
            sums = {}
            for (item_id, _sub), value in data.items():
                sums[item_id] = sums.get(item_id, 0.0) + value
            return sums
        sums = {id(data): per_item(data) for data in (accepted, waiting, raw)}

        def total(data, item):
            result = sums[id(data)].get(item.id, 0.0)
            if item.source_item_id:         # the owner item's measurements of work this subcontractor did
                shared = data.get((item.source_item_id.id, item.contract_id.id), 0.0)
                result += item.source_item_id.uom_id._compute_quantity(shared, item.uom_id, round=False)
            return result
        for record, item in zip(self, items):
            record.accepted_qty = total(accepted, item)
            record.review_qty = total(waiting, item) + total(raw, item) - record.accepted_qty
            record.measured_qty = record.accepted_qty + record.review_qty
            record.certified_qty = done.get(item.id, 0.0)
            record.available_qty = record.accepted_qty - record.certified_qty
            record.remaining_qty = item.planned_qty - record.certified_qty

    def _last_certified(self):
        """(price, quantity) of the certified work that was certified last. Taking work back starts from there."""
        self.ensure_one()
        lots = []           # [line, price, quantity still certified]
        lines = self.sudo().certificate_line_ids.filtered(
            lambda x: x.certificate_id.state == 'approved' and not x.is_adjustment)
        for line in lines.sorted(lambda x: (x.certificate_id.number, x.id)):
            if line.quantity >= 0 and not line.reversal_line_id:
                lots.append([line, line.unit_price, line.quantity])
                continue
            left = -line.quantity
            if line.reversal_line_id:       # exactly the lot it reverses; a reversed correction gives its lot back
                if left < 0:
                    lots.append([line, line.unit_price, -left])
                for lot in lots:
                    if lot[0] == line.reversal_line_id:
                        lot[2] -= left
                continue
            for lot in reversed(lots):
                part = min(lot[2], left)
                lot[2] -= part
                left -= part
        lots = [lot for lot in lots if not qty_zero(self.uom_id, lot[2])]
        price, held = lots[-1][1] if lots else 0.0, 0.0
        for _line, own, quantity in reversed(lots):
            if own != price:
                break
            held += quantity
        return price, held

    def _refresh_current(self):
        """Point at the row of the BOQ in force."""
        rows = {}
        for line in self.contract_id.boq_id.line_ids:
            rows.setdefault(line.item_id, line)
        for item in self:
            line = rows.get(item, self.env['ncollection.construction.boq.line'])
            item.write({'current_line_id': line.id, 'planned_qty': line.quantity, 'name': line.name or item.name})

    def _open(self, model, name, domain):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': name, 'view_mode': 'list,form', 'domain': domain,
                'res_model': 'ncollection.construction.%s' % model}

    def _family(self):
        owner = self.source_item_id or self
        return owner | owner.sudo().share_item_ids

    def action_trace_certificates(self):
        return self._open('certificate', self.env._('Owner certificates'), [
            ('line_ids.item_id', 'in', self._family().ids), ('direction', '=', 'owner')])

    def action_trace_subcertificates(self):
        return self._open('certificate', self.env._('Subcontract certificates'), [
            ('line_ids.item_id', 'in', self._family().ids), ('direction', '=', 'subcontract')])

    def action_trace_materials(self):
        return self._open('material.request', self.env._('Material requests'), [
            ('line_ids.item_id', 'in', self._family().ids)])

    def action_trace_expenses(self):
        return self._open('expense', self.env._('Site expenses'), [('line_ids.item_id', 'in', self._family().ids)])


class ConstructionBoqLine(models.Model):
    _name = 'ncollection.construction.boq.line'
    _inherit = 'ncollection.construction.line'
    _description = 'BOQ line'
    _order = 'boq_id, sequence, id'
    _parent_store = True
    _document_field = 'boq_id'

    boq_id = fields.Many2one('ncollection.construction.boq', required=True, index=True, ondelete='cascade')
    contract_id = fields.Many2one(related='boq_id.contract_id', store=True, index=True)
    project_id = fields.Many2one(related='boq_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='boq_id.company_id', store=True)
    currency_id = fields.Many2one(related='boq_id.currency_id')
    sequence = fields.Integer(default=10)
    kind = fields.Selection(KINDS, required=True, default='item')
    parent_id = fields.Many2one('ncollection.construction.boq.line', index=True, ondelete='cascade',
                                domain="[('boq_id', '=', boq_id), ('kind', '!=', 'item')]")
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many('ncollection.construction.boq.line', 'parent_id')
    code = fields.Char(required=True)
    name = fields.Char(string='Description', required=True)
    uom_id = fields.Many2one('uom.uom', string='Unit')
    quantity = fields.Float(digits='Product Unit')
    item_id = fields.Many2one('ncollection.construction.boq.item', readonly=True, copy=False, index=True,
                              ondelete='restrict')
    source_item_id = fields.Many2one(
        'ncollection.construction.boq.item', string='Owner item', ondelete='restrict',
        domain="[('contract_id.direction', '=', 'owner'), ('project_id', '=', project_id)]")
    task_id = fields.Many2one('project.task', string='Activity', domain="[('project_id', '=', project_id)]")
    date_start = fields.Date(string='Planned start')
    date_end = fields.Date(string='Planned end')
    weight = fields.Float(help="Share in the project's progress. Empty: the line's value.")

    pricing = fields.Selection([('manual', 'Entered price'), ('markup', 'Markup on cost'),
                                ('margin', 'Margin of the price')],
                               default='manual', required=True)
    pricing_percent = fields.Float(string='Markup / margin %')
    # a rate keeps the decimals of "Product Price"; the amount is what is rounded to the currency
    manual_price = fields.Float(string='Entered price', digits='Product Price',
                                groups='ncollection_construction.group_price')
    unit_price = fields.Float(compute='_compute_price', store=True, digits='Product Price',
                              groups='ncollection_construction.group_price')
    amount = fields.Monetary(compute='_compute_amount', store=True, recursive=True,
                             groups='ncollection_construction.group_price')
    resource_ids = fields.One2many('ncollection.construction.resource', 'line_id', string='Rate analysis',
                                   groups='ncollection_construction.group_resource')
    manual_cost = fields.Float(string='Entered cost', digits='Product Price',
                               groups='ncollection_construction.group_estimate')
    unit_cost = fields.Float(compute='_compute_cost', store=True, digits='Product Price',
                             groups='ncollection_construction.group_estimate')
    cost = fields.Monetary(compute='_compute_amount', store=True, recursive=True,
                           groups='ncollection_construction.group_estimate')

    _code_unique = models.Constraint('unique(boq_id, code)', 'This code is already used in the BOQ.')
    _quantity_positive = models.Constraint('CHECK(quantity >= 0)', 'A quantity cannot be negative.')
    _percent_range = models.Constraint(
        "CHECK(pricing <> 'margin' OR (pricing_percent >= 0 AND pricing_percent < 100))",
        'A margin is below 100%.')

    @api.depends('code', 'name')
    def _compute_display_name(self):
        for line in self:
            line.display_name = '%s %s' % (line.code or '', line.name or '')

    @api.depends('resource_ids.amount', 'manual_cost')
    def _compute_cost(self):
        for line in self:
            line.unit_cost = sum(line.resource_ids.mapped('amount')) if line.resource_ids else line.manual_cost

    @api.depends('pricing', 'pricing_percent', 'manual_price', 'unit_cost')
    def _compute_price(self):
        """Markup is a share of the COST, margin a share of the PRICE: 90 with 10% margin sells for 100, not 99."""
        for line in self:
            if line.pricing == 'markup':
                price = line.unit_cost * (1 + line.pricing_percent / 100.0)
            elif line.pricing == 'margin':
                price = line.unit_cost / (1 - line.pricing_percent / 100.0)
            else:
                price = line.manual_price
            line.unit_price = line.currency_id.round(price) if line.currency_id and line.pricing != 'manual' else price

    @api.depends('kind', 'quantity', 'unit_price', 'unit_cost', 'child_ids.amount', 'child_ids.cost')
    def _compute_amount(self):
        for line in self:
            currency = line.currency_id or self.env.company.currency_id
            if line.kind == 'item':
                line.amount = currency.round(line.quantity * line.unit_price)
                line.cost = currency.round(line.quantity * line.unit_cost)
            else:
                line.amount = sum(line.child_ids.mapped('amount'))
                line.cost = sum(line.child_ids.mapped('cost'))

    @api.constrains('parent_id', 'kind', 'boq_id')
    def _check_tree(self):
        if self._has_cycle():
            raise ValidationError(self.env._("A title cannot be placed under itself."))
        for line in self:
            parent = line.parent_id
            if parent and parent.boq_id != line.boq_id:
                raise ValidationError(self.env._("The title belongs to another BOQ."))
            if parent and parent.kind == 'item':
                raise ValidationError(self.env._("A work item has nothing under it."))
            if line.kind == 'main' and parent:
                raise ValidationError(self.env._("A main title is at the top."))
            if line.kind == 'item' and line.child_ids:
                raise ValidationError(self.env._("A work item has nothing under it."))

    @api.constrains('source_item_id', 'boq_id')
    def _check_source(self):
        for line in self.filtered('source_item_id'):
            contract, source = line.boq_id.contract_id, line.source_item_id
            if contract.direction != 'subcontract' or source.project_id != contract.project_id \
                    or source.contract_id.direction != 'owner':
                raise ValidationError(self.env._("An owner item is chosen on a subcontract of the same project."))
            if contract.owner_contract_id and source.contract_id != contract.owner_contract_id:
                raise ValidationError(self.env._("The item belongs to another owner contract."))
            if line.uom_id and not line.uom_id._has_common_reference(source.uom_id):
                raise ValidationError(self.env._("The unit cannot be converted to the owner item's unit."))

    @api.constrains('task_id', 'project_id')
    def _check_task(self):
        for line in self.filtered('task_id'):
            if line.task_id.project_id != line.project_id:
                raise ValidationError(self.env._("The activity belongs to another project."))

    def _planned_share(self):
        """How much of the line should be done by today, in percent, on a straight line between its dates, the
        contract's when it has none, or the project's."""
        self.ensure_one()
        start = self.date_start or self.contract_id.date_start or self.contract_id.project_id.date_start
        end = self.date_end or self.contract_id.date_end or self.contract_id.project_id.date
        today = fields.Date.context_today(self)
        if not start or not end or today < start:
            return 0.0
        if today >= end or end <= start:
            return 100.0
        return float_round(100.0 * ((today - start).days + 1) / ((end - start).days + 1), precision_digits=2)

    def _ensure_items(self):
        Item = self.env['ncollection.construction.boq.item'].sudo()
        for line in self.filtered(lambda x: x.kind == 'item' and x.boq_id.contract_id and not x.item_id):
            line.sudo().item_id = Item.create({
                'contract_id': line.boq_id.contract_id.id, 'code': line.code, 'name': line.name,
                'uom_id': line.uom_id.id,
                'source_item_id': line.source_item_id.id})


class ConstructionResource(models.Model):
    """One resource of a work item's rate analysis, per ONE unit of the item."""
    _name = 'ncollection.construction.resource'
    _description = 'Rate analysis line'
    _order = 'line_id, kind, id'

    line_id = fields.Many2one('ncollection.construction.boq.line', required=True, index=True, ondelete='cascade')
    project_id = fields.Many2one(related='line_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='line_id.company_id', store=True)
    currency_id = fields.Many2one(related='line_id.currency_id')
    kind = fields.Selection(RESOURCES, required=True, default='material')
    product_id = fields.Many2one('product.product', ondelete='restrict')
    name = fields.Char(string='Description', compute='_compute_name', store=True, precompute=True, readonly=False,
                       required=True)
    uom_id = fields.Many2one('uom.uom', string='Unit', compute='_compute_uom', store=True, precompute=True,
                             readonly=False)
    factor = fields.Float(string='Per unit', default=1.0, digits='Product Unit',
                          help="Quantity for one unit of the item.")
    waste_percent = fields.Float(string='Waste %')
    unit_cost = fields.Float(digits='Product Price', groups='ncollection_construction.group_estimate')
    amount = fields.Float(string='Cost per unit', compute='_compute_amount', store=True, digits='Product Price',
                          groups='ncollection_construction.group_estimate')

    _factor_positive = models.Constraint('CHECK(factor >= 0 AND waste_percent >= 0)', 'Quantities cannot be negative.')

    @api.depends('product_id')
    def _compute_name(self):
        for resource in self:
            if resource.product_id:
                resource.name = resource.name or resource.product_id.display_name

    @api.depends('product_id')
    def _compute_uom(self):
        for resource in self:
            if resource.product_id:
                resource.uom_id = resource.uom_id or resource.product_id.uom_id

    @api.depends('factor', 'waste_percent', 'unit_cost')
    def _compute_amount(self):
        for resource in self:
            resource.amount = resource.factor * (1 + resource.waste_percent / 100.0) * resource.unit_cost

    @api.constrains('product_id', 'uom_id')
    def _check_uom(self):
        for resource in self.filtered(lambda r: r.product_id and r.uom_id):
            if not resource.uom_id._has_common_reference(resource.product_id.uom_id):
                raise ValidationError(self.env._(
                    "%s: the unit cannot be converted to the product's unit.", resource.product_id.display_name))

    @api.onchange('product_id')
    def _onchange_product_id(self):
        if self.product_id:
            self.unit_cost = self.product_id.standard_price

    def _copy_values(self):
        return {'kind': self.kind, 'product_id': self.product_id.id, 'name': self.name, 'uom_id': self.uom_id.id,
                'factor': self.factor, 'waste_percent': self.waste_percent, 'unit_cost': self.unit_cost}

    def _needed_qty(self):
        """Quantity for the whole line, in the resource's unit."""
        self.ensure_one()
        return self.line_id.quantity * self.factor * (1 + self.waste_percent / 100.0)

    def _require_line(self):
        if not self.env.su:
            self.line_id.boq_id._require_editable()

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._require_line()
        return records

    def write(self, vals):
        self._require_line()
        result = super().write(vals)
        self._require_line()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_editable(self):
        self._require_line()
