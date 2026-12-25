# -*- coding: utf-8 -*-
"""The cost budget of an owner contract, version by version. An approved version never changes: 900 stays 900 after 950
is approved, and the two are compared line by line."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .boq import RESOURCES


class ConstructionBudget(models.Model):
    _name = 'ncollection.construction.budget'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin']
    _description = 'Construction budget'
    _order = 'contract_id, version desc'

    name = fields.Char(compute='_compute_name', store=True)
    contract_id = fields.Many2one('ncollection.construction.contract', required=True, index=True, ondelete='restrict',
                                  domain=[('direction', '=', 'owner')])
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Company currency')
    version = fields.Integer(readonly=True, copy=False)
    date = fields.Date(default=fields.Date.context_today, required=True)
    reason = fields.Char(string='What changed')
    previous_id = fields.Many2one('ncollection.construction.budget', readonly=True, copy=False)
    line_ids = fields.One2many('ncollection.construction.budget.line', 'budget_id', copy=True)
    amount_total = fields.Monetary(compute='_compute_total', store=True, recursive=True)
    difference = fields.Monetary(string='Change from the previous version', compute='_compute_total', store=True)
    in_force = fields.Boolean(readonly=True, copy=False)

    _version_unique = models.Constraint('unique(contract_id, version)', 'This budget version already exists.')
    _nc_report = 'ncollection_construction.report_budget'

    @api.depends('contract_id.name', 'version')
    def _compute_name(self):
        for budget in self:
            budget.name = '%s / B%s' % (budget.contract_id.name or '', budget.version)

    @api.depends('line_ids.amount', 'previous_id.amount_total')
    def _compute_total(self):
        for budget in self:
            budget.amount_total = sum(budget.line_ids.mapped('amount'))
            budget.difference = budget.amount_total - budget.previous_id.amount_total

    @api.model_create_multi
    def create(self, vals_list):
        budgets = super().create(vals_list)
        for budget in budgets.sudo():
            others = self.sudo().search([('contract_id', '=', budget.contract_id.id), ('id', '!=', budget.id)])
            budget.version = max(others.mapped('version') or [0]) + 1
            budget.previous_id = others.filtered('in_force')[:1]
        return budgets

    def _approval_amount(self):
        return self.amount_total

    def _check_ready(self):
        if not self.line_ids:
            raise UserError(self.env._("The budget is empty."))

    def _before_approved(self):
        self.contract_id._construction_lock()
        self.search([('contract_id', '=', self.contract_id.id), ('in_force', '=', True)]).in_force = False
        self.in_force = True

    def _before_cancel(self):
        if self.in_force:
            raise UserError(self.env._("Approve another version before cancelling the budget in force."))

    def action_from_estimate(self):
        """Fill the draft from the rate analysis of the BOQ in force (or being prepared)."""
        for budget in self:
            budget._require_editable()
            contract = budget.contract_id.sudo()
            boq = contract.boq_id or contract.boq_ids[:1]
            rows = {}
            for line in boq.line_ids.filtered(lambda x: x.kind == 'item'):
                parts = line.resource_ids and [(r.kind, r.amount) for r in line.resource_ids] \
                    or [('indirect', line.unit_cost)]
                for kind, amount in parts:
                    rows[line, kind] = rows.get((line, kind), 0.0) + amount * line.quantity
            budget.line_ids = [(5, 0, 0)] + [(0, 0, {
                'item_id': line.item_id.id, 'code': line.code, 'name': line.name, 'kind': kind,
                'amount': contract.currency_id._convert(amount, budget.currency_id, budget.company_id, budget.date)})
                for (line, kind), amount in rows.items() if amount]

    def action_new_version(self):
        self.ensure_one()
        new = self.copy({'reason': False, 'date': fields.Date.context_today(self)})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id, 'view_mode': 'form'}

    def _nc_print_kind_label(self):
        return self.env._('Estimate and budget')


class ConstructionBudgetLine(models.Model):
    _name = 'ncollection.construction.budget.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Construction budget line'
    _order = 'budget_id, code, id'
    _document_field = 'budget_id'

    budget_id = fields.Many2one('ncollection.construction.budget', required=True, index=True, ondelete='cascade')
    contract_id = fields.Many2one(related='budget_id.contract_id', store=True, index=True)
    project_id = fields.Many2one(related='budget_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='budget_id.company_id', store=True)
    currency_id = fields.Many2one(related='budget_id.currency_id')
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item',
                              domain="[('contract_id', '=', contract_id)]")
    code = fields.Char(compute='_compute_code', store=True, readonly=False)
    name = fields.Char(string='Description', compute='_compute_name', store=True, readonly=False)
    kind = fields.Selection(RESOURCES + [('other', 'Other')], string='Cost type', required=True, default='material')
    amount = fields.Monetary(required=True)

    @api.depends('item_id')
    def _compute_code(self):
        for line in self:
            if line.item_id:
                line.code = line.item_id.code

    @api.depends('item_id')
    def _compute_name(self):
        for line in self:
            if line.item_id:
                line.name = line.item_id.name

    @api.constrains('item_id', 'budget_id')
    def _check_item(self):
        for line in self:
            if line.item_id and line.item_id.contract_id != line.budget_id.contract_id:
                raise ValidationError(self.env._("The work item belongs to another contract."))
