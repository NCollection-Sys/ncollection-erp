# -*- coding: utf-8 -*-
"""Actual, committed and forecast cost of a project. Three figures that are never mixed:

    actual      posted journal items on expense accounts carrying the project's cost centre, plus the value Inventory
                gave to material used on site when no journal item carries it
    committed   what approved subcontracts and confirmed purchase orders still have to bill, for work not in actual
    forecast    actual + committed + the approved estimate of everything not committed yet (EAC)

Timesheet lines are an estimate of effort, not a posted cost, so they are shown apart. The payroll the accountant
posted is the cost, and an allocation moves it to the projects without adding to it."""
from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .expense import COST_TYPES


class ConstructionCost(models.AbstractModel):
    _name = 'ncollection.construction.cost'
    _description = 'Project cost figures'

    @api.model
    def _analytic_domain(self, projects, date=None, date_from=None):
        """Actual cost lines. A picking line is kept only when its stock move posted no journal entry carrying it."""
        domain = [('account_id', 'in', projects.sudo().account_id.ids), ('company_id', 'in', projects.company_id.ids),
                  '|', ('general_account_id.internal_group', '=', 'expense'),
                  '&', ('general_account_id', '=', False), ('category', '=', 'picking_entry')]
        if 'is_timesheet' in self.env['account.analytic.line']._fields:
            domain += [('is_timesheet', '=', False)]
        elif 'employee_id' in self.env['account.analytic.line']._fields:
            domain += [('employee_id', '=', False)]
        if date:
            domain += [('date', '<=', date)]
        if date_from:
            domain += [('date', '>=', date_from)]
        return domain

    @api.model
    def _committed(self, project, date=None):
        """[(source, amount)] in company currency."""
        project, rows = project.sudo(), []
        company, currency = project.company_id, project.company_id.currency_id
        day = date or fields.Date.context_today(self)
        for contract in project.nc_contract_ids.filtered(lambda c: c.direction == 'subcontract'
                                                         and c.state == 'approved'):
            billed = 0.0
            for certificate in contract.certificate_ids.filtered(lambda c: c.kind == 'progress'
                                                                 and c.state == 'approved'):
                if certificate.is_opening or certificate.move_id.state == 'posted' and certificate.move_id.date <= day:
                    billed += certificate.gross_amount
            left = contract.revised_amount - billed
            if left > 0:
                rows.append((contract, contract.currency_id._convert(
                    contract._net_of_tax(left), currency, company, day)))
        if 'purchase.order.line' in self.env and project.account_id:
            Line = self.env['purchase.order.line'].sudo()
            lines = Line.search([('order_id.state', '=', 'purchase'), ('order_id.company_id', '=', company.id),
                                 ('analytic_distribution', 'in', project.account_id.ids)])
            for line in lines:
                share = sum(p for key, p in (line.analytic_distribution or {}).items()
                            if str(project.account_id.id) in key.split(',')) / 100.0
                left = max(line.product_qty - line.qty_invoiced, 0.0) * share * (
                    line.price_subtotal / line.product_qty if line.product_qty else 0.0)
                if left > 0:
                    rows.append((line.order_id, line.currency_id._convert(left, currency, company, day)))
            # stored material: ordered for this project, and not used yet
            Allocation = self.env['ncollection.construction.material.allocation'].sudo()
            for plan in self.env['ncollection.construction.material.plan']._rows(project):
                if plan['ordered'] <= plan['used']:
                    continue
                orders = Allocation.search([('project_id', '=', project.id), (
                    'request_line_id.product_id', '=', plan['product'].id),
                    ('request_line_id.item_id', '=', plan['item'].id)])
                bought = orders._purchase_lines().filtered(lambda x: x.order_id.state == 'purchase')
                stored = bought.filtered(lambda x: not x.analytic_distribution)
                quantity = sum(x.product_uom_id._compute_quantity(x.product_qty, plan['product'].uom_id,
                                                                  round=False) for x in stored)
                # a request for quotation commits nothing: only confirmed orders count
                confirmed = sum(a.request_line_id.uom_id._compute_quantity(
                    a._quantities()[0], plan['product'].uom_id, round=False)
                    for a in orders if a._purchase_lines() & stored)
                waiting = max(min(confirmed, quantity) - plan['used'], 0.0)
                if waiting:
                    value = sum(x.currency_id._convert(x.price_subtotal, currency, company, day) for x in stored)
                    rows.append((stored.order_id[:1], value / quantity * waiting))
        return rows

    @api.model
    def _summary(self, project, date=None):
        project = project.sudo()
        currency = project.company_id.currency_id
        day = date or fields.Date.context_today(self)
        Line = self.env['account.analytic.line'].sudo()
        actual = -sum(Line.search(self._analytic_domain(project,
                                                        date)).mapped('amount')) if project.account_id else 0.0
        committed = sum(amount for _source, amount in self._committed(project, date))
        estimate = self.env['ncollection.construction.forecast'].sudo().search([
            ('project_id', '=', project.id), ('state', '=', 'approved'), ('date', '<=', day)],
            order='date desc, id desc', limit=1)
        contracts = project.nc_contract_ids.filtered(lambda c: c.direction == 'owner' and c._is_live())
        budgets = self.env['ncollection.construction.budget'].sudo().search([
            ('project_id', '=', project.id), ('in_force', '=', True)])

        def company_amount(contract, amount):
            return contract.currency_id._convert(contract._net_of_tax(amount), currency, project.company_id, day)
        revised = sum(company_amount(c, c._value_at(date)) for c in contracts)
        invoiced = 0.0
        if project.account_id:
            invoiced = sum(Line.search([
                ('account_id', '=', project.account_id.id), ('general_account_id.internal_group', '=', 'income'),
                ('date', '<=', day)]).mapped('amount'))
        effort = 0.0
        if 'employee_id' in Line._fields and project.account_id:
            effort = -sum(Line.search([('account_id', '=', project.account_id.id), ('employee_id', '!=', False),
                                       ('general_account_id', '=', False), ('date', '<=', day)]).mapped('amount'))
        budget = sum(budgets.mapped('amount_total'))
        # With no approved estimate of what remains, the budget is the best known total; with neither, nobody has said
        # what the project will cost, and the reports leave the forecast empty instead of showing a false margin.
        spent = actual + committed
        forecast = spent + estimate.amount_total if estimate else max(spent, budget)
        return {'actual': actual, 'committed': committed, 'estimate': estimate.amount_total, 'forecast': forecast,
                'forecast_known': bool(estimate or budget),
                'budget': budget, 'revised': revised,
                'original': sum(company_amount(c, c.original_amount) for c in contracts),
                'variations': sum(company_amount(c, sum(c.variation_ids.filtered(
                    lambda v: v.state == 'approved' and v.effective_date <= day).mapped('amount_delta')))
                    for c in contracts),
                'certified': sum(company_amount(c, sum(c.certificate_ids.filtered(
                    lambda x: x.state == 'approved' and x.date <= day).mapped('gross_amount'))) for c in contracts),
                'revenue': invoiced,
                'profit': invoiced - actual, 'margin_to_date': revised - actual, 'forecast_margin': revised - forecast,
                'overrun': budget and max(forecast - budget, 0.0), 'effort_estimate': effort}


class ConstructionForecast(models.Model):
    _name = 'ncollection.construction.forecast'
    _inherit = ['ncollection.construction.workflow']
    _description = 'Remaining cost estimate'
    _order = 'date desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(default=fields.Date.context_today, required=True)
    line_ids = fields.One2many('ncollection.construction.forecast.line', 'forecast_id', copy=True)
    amount_total = fields.Monetary(compute='_compute_total', store=True,
                                   help="Only what is neither spent nor committed on an order or a subcontract.")

    @api.depends('project_id', 'date')
    def _compute_name(self):
        for forecast in self:
            forecast.name = '%s %s' % (forecast.project_id.display_name or '', forecast.date or '')

    @api.depends('line_ids.amount')
    def _compute_total(self):
        for forecast in self:
            forecast.amount_total = sum(forecast.line_ids.mapped('amount'))

    def _approval_amount(self):
        return self.amount_total


class ConstructionForecastLine(models.Model):
    _name = 'ncollection.construction.forecast.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Remaining cost line'
    _document_field = 'forecast_id'

    forecast_id = fields.Many2one('ncollection.construction.forecast', required=True, index=True, ondelete='cascade')
    project_id = fields.Many2one(related='forecast_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='forecast_id.company_id', store=True)
    currency_id = fields.Many2one(related='forecast_id.currency_id')
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item',
                              domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    kind = fields.Selection(COST_TYPES, string='Cost type', required=True, default='other')
    name = fields.Char(string='Description', required=True)
    amount = fields.Monetary(required=True)


class ConstructionAllocation(models.Model):
    """Moves a posted cost (payroll, equipment, overhead) to the projects that caused it. The account is the same on
    both sides, so the ledger total does not change: 1000 of salaries stays 1000, shared 600 and 400."""
    _name = 'ncollection.construction.allocation'
    _inherit = ['ncollection.construction.workflow', 'nc.attachment.mixin']
    _description = 'Cost allocation'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    kind = fields.Selection([('labor', 'Posted payroll'), ('equipment', 'Equipment'), ('transport', 'Transport'),
                             ('indirect', 'Overhead')], required=True, default='labor')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(default=fields.Date.context_today, required=True)
    source_line_id = fields.Many2one(
        'account.move.line', string='Posted cost', required=True, ondelete='restrict', index=True,
        domain="[('company_id', '=', company_id), ('parent_state', '=', 'posted'), "
               "('account_id.internal_group', '=', 'expense'), ('debit', '>', 0)]")
    source_amount = fields.Monetary(related='source_line_id.debit', string='Cost')
    basis = fields.Char(required=True, help="How the shares were set, for example hours worked.")
    line_ids = fields.One2many('ncollection.construction.allocation.line', 'allocation_id', copy=True)
    move_id = fields.Many2one('account.move', string='Entry', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        allocations = super().create(vals_list)
        for allocation in allocations:
            allocation.sudo().name = self.env['ir.sequence'].with_company(allocation.company_id).next_by_code(
                'ncollection.construction.allocation') or '/'
        return allocations

    def _approval_project(self):
        return self.env['project.project']

    def _approval_amount(self):
        return sum(self.sudo().line_ids.mapped('amount'))

    def _check_ready(self):
        source, currency = self.sudo().source_line_id, self.currency_id
        if source.parent_state != 'posted' or source.company_id != self.company_id \
                or source.account_id.internal_group != 'expense' or source.debit <= 0:
            raise UserError(self.env._("Choose a posted cost of %s.", self.company_id.name))
        if not self.line_ids:
            raise UserError(self.env._("Add the projects that share the cost."))
        self.env['ncollection.construction.posting'].sudo()._touch(source)
        done = sum(self.sudo().search([('source_line_id', '=', source.id), ('state', '=', 'approved'),
                                       ('id', '!=', self.id)]).line_ids.mapped('amount'))
        if currency.compare_amounts(done + sum(self.line_ids.mapped('amount')), source.debit) > 0:
            raise UserError(self.env._("Only %s of this cost is not allocated yet.",
                                       currency.format(source.debit - done)))

    def _before_approved(self):
        self._check_ready()
        source = self.source_line_id
        policy = self.env['ncollection.construction.policy']._for(self.company_id, self.date)
        total = sum(self.line_ids.mapped('amount'))
        lines = [Command.create({
            'account_id': source.account_id.id, 'name': '%s: %s' % (self.name, line.project_id.display_name),
            'debit': line.amount, 'credit': 0.0, 'tax_ids': [Command.clear()],
            'analytic_distribution': {str(line.project_id.account_id.id): 100.0}}) for line in self.line_ids]
        lines.append(Command.create({
            'account_id': source.account_id.id, 'name': '%s: %s' % (self.name, source.name or source.move_id.name),
            'debit': 0.0, 'credit': total, 'tax_ids': [Command.clear()],
            'analytic_distribution': source.analytic_distribution or False}))
        self.move_id = self.env['ncollection.construction.posting']._post_entry(
            self, 'allocation', policy.journal_id, self.date, lines)

    def _before_cancel(self):
        if self.state == 'approved':
            self.env['ncollection.construction.posting']._reverse_entry(self, 'allocation')


class ConstructionAllocationLine(models.Model):
    _name = 'ncollection.construction.allocation.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Cost share'
    _document_field = 'allocation_id'

    allocation_id = fields.Many2one('ncollection.construction.allocation', required=True, index=True,
                                    ondelete='cascade')
    company_id = fields.Many2one(related='allocation_id.company_id', store=True)
    currency_id = fields.Many2one(related='allocation_id.currency_id')
    kind = fields.Selection(related='allocation_id.kind', store=True)
    state = fields.Selection(related='allocation_id.state', store=True)
    date = fields.Date(related='allocation_id.date', store=True)
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain="[('is_construction', '=', True), ('company_id', '=', company_id)]")
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item',
                              domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    percent = fields.Float(string='Share %')
    hours = fields.Float(help="Information only. Hours are not a cost here.")
    amount = fields.Monetary(compute='_compute_amount', store=True, readonly=False)

    _amount_positive = models.Constraint('CHECK(amount >= 0 AND percent >= 0)', 'The amount must be positive.')

    @api.depends('percent', 'allocation_id.source_line_id')
    def _compute_amount(self):
        for line in self:
            if line.percent:
                line.amount = line.currency_id.round(
                    line.allocation_id.sudo().source_line_id.debit * line.percent / 100.0)

    @api.constrains('project_id', 'item_id', 'allocation_id')
    def _check_project(self):
        for line in self:
            if line.project_id.company_id != line.company_id or not line.project_id.is_construction:
                raise ValidationError(self.env._("The project belongs to another company."))
            if not line.project_id.sudo().account_id:
                raise ValidationError(self.env._("%s has no cost centre.", line.project_id.display_name))
            if line.item_id and line.item_id.project_id != line.project_id:
                raise ValidationError(self.env._("%s belongs to another project.", line.item_id.display_name))
