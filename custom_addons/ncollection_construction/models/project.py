# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .workflow import without_defaults


class ConstructionProjectType(models.Model):
    _name = 'ncollection.construction.project.type'
    _description = 'Construction project type'
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)


class ProjectProject(models.Model):
    _inherit = 'project.project'

    is_construction = fields.Boolean(string='Construction project', index=True, tracking=True)
    nc_code = fields.Char(string='Project code', copy=False, index=True)
    nc_type_id = fields.Many2one('ncollection.construction.project.type', string='Project type')
    nc_location = fields.Char(string='Site location')
    nc_consultant_id = fields.Many2one('res.partner', string='Consultant')
    nc_member_ids = fields.Many2many(
        'res.users', 'nc_construction_member_rel', 'project_id', 'user_id', string='Project team',
        domain=[('share', '=', False)],
        help="Only the project manager, this team and the construction managers see the project and its documents.")
    nc_value = fields.Monetary(string='Expected value', currency_field='currency_id',
                               groups='ncollection_construction.group_price')
    nc_baseline_start = fields.Date(string='Baseline start', readonly=True, copy=False)
    nc_baseline_end = fields.Date(string='Baseline end', readonly=True, copy=False)
    nc_require_inspection = fields.Boolean(
        string='Quality gate', help="Work is accepted only for items whose latest inspection passed.")
    nc_stage = fields.Selection([('planning', 'Planning'), ('execution', 'Execution'), ('handover', 'Handover'),
                                 ('closed', 'Closed')], string='Project stage', default='planning', readonly=True,
                                copy=False, tracking=True)
    nc_contract_ids = fields.One2many('ncollection.construction.contract', 'project_id', string='Contracts')
    nc_contract_count = fields.Integer(compute='_compute_nc_counts')
    nc_boq_count = fields.Integer(compute='_compute_nc_counts')
    nc_certificate_count = fields.Integer(compute='_compute_nc_counts')
    nc_subcertificate_count = fields.Integer(compute='_compute_nc_counts')
    nc_measurement_count = fields.Integer(compute='_compute_nc_counts')
    nc_variation_count = fields.Integer(compute='_compute_nc_counts')
    nc_material_count = fields.Integer(compute='_compute_nc_counts')
    nc_expense_count = fields.Integer(compute='_compute_nc_counts')
    nc_custody_count = fields.Integer(compute='_compute_nc_counts')
    nc_payment_count = fields.Integer(compute='_compute_nc_counts')
    nc_inspection_count = fields.Integer(compute='_compute_nc_counts')
    nc_progress_actual = fields.Float(string='Actual progress %', compute='_compute_nc_progress', compute_sudo=True)
    nc_progress_planned = fields.Float(string='Planned progress %', compute='_compute_nc_progress', compute_sudo=True)
    nc_progress_gap = fields.Float(string='Progress gap', compute='_compute_nc_progress', compute_sudo=True)
    # an id and not a Many2one: Inventory is an optional application
    nc_site_location_ref = fields.Integer(string='Site store', readonly=True, copy=False)
    nc_site_location_name = fields.Char(string='Site store name', compute='_compute_nc_site_location_name')

    _nc_code_unique = models.UniqueIndex('(company_id, nc_code) WHERE nc_code IS NOT NULL',
                                         'This project code is already used.')

    _NC_COUNTS = {
        'nc_contract_count': ('contract', []),
        'nc_boq_count': ('boq', [('is_template', '=', False)]),
        'nc_certificate_count': ('certificate', [('direction', '=', 'owner')]),
        'nc_subcertificate_count': ('certificate', [('direction', '=', 'subcontract')]),
        'nc_measurement_count': ('measurement', []), 'nc_variation_count': ('variation', []),
        'nc_material_count': ('material.request', []), 'nc_expense_count': ('expense', []),
        'nc_custody_count': ('custody', []), 'nc_payment_count': ('payment.request', []),
        'nc_inspection_count': ('inspection', []),
    }

    def _compute_nc_counts(self):
        for name, (model, domain) in self._NC_COUNTS.items():
            Model = self.env['ncollection.construction.%s' % model]
            counts = {p.id: n for p, n in Model._read_group(
                domain + [('project_id', 'in', self.ids)], ['project_id'], ['__count'])} \
                if Model.has_access('read') else {}
            for project in self:
                project[name] = counts.get(project.id, 0)

    def _compute_nc_progress(self):
        """Weighted by the BOQ: each item's share is its weight, or its value when no weight was given."""
        for project in self:
            planned = actual = total = 0.0
            for contract in project.sudo().nc_contract_ids.filtered(lambda c: c.direction == 'owner' and c._is_live()):
                for line in contract.boq_id.line_ids.filtered(lambda x: x.kind == 'item' and x.quantity):
                    weight = line.weight or line.amount
                    total += weight
                    actual += weight * min(line.item_id.accepted_qty / line.quantity, 1.0)
                    planned += weight * line._planned_share() / 100.0
            project.nc_progress_actual = 100.0 * actual / total if total else 0.0
            project.nc_progress_planned = 100.0 * planned / total if total else 0.0
            project.nc_progress_gap = project.nc_progress_actual - project.nc_progress_planned

    def _compute_nc_site_location_name(self):
        Location = self.env.get('stock.location')
        for project in self:
            place = Location.sudo().browse(project.nc_site_location_ref).exists() \
                if Location is not None and project.nc_site_location_ref else False
            project.nc_site_location_name = place.complete_name if place else False

    @api.model_create_multi
    def create(self, vals_list):
        server = ('nc_stage', 'nc_baseline_start', 'nc_baseline_end', 'nc_site_location_ref')
        self = self.with_env(self.env(context=without_defaults(self.env.context, server)))
        for vals in vals_list:
            if not self.env.su:
                for name in server:
                    vals.pop(name, None)
            if vals.get('is_construction', self.env.context.get('default_is_construction')):
                if not self.env.su:     # another project's cost centre would show its ledger here
                    vals.pop('account_id', None)
                vals['is_construction'] = True
                if not self.env.su and not self.env.user.has_group('ncollection_construction.group_manager'):
                    raise UserError(self.env._("Only a Construction Manager opens a construction project."))
                company = self.env['res.company'].browse(vals.get('company_id')) or self.env.company
                vals['company_id'] = company.id
                vals.setdefault('nc_code', self.env['ir.sequence'].with_company(company).next_by_code(
                    'ncollection.construction.project'))
        # the cost centre comes first and from the server: opening a project needs no right to edit them
        missing = [vals for vals in vals_list if vals.get('is_construction') and not vals.get('account_id')]
        if missing:
            accounts = self.env['account.analytic.account'].sudo().create(
                self.sudo()._get_values_analytic_account_batch(missing))
            for vals, account in zip(missing, accounts):
                vals['account_id'] = account.id
        return super().create(vals_list)

    def write(self, vals):
        if 'is_construction' in vals and not self.env.su \
                and not self.env.user.has_group('ncollection_construction.group_manager'):
            raise UserError(self.env._("Only a Construction Manager opens a construction project."))
        guarded = {'nc_stage', 'nc_baseline_start', 'nc_baseline_end', 'nc_site_location_ref'}
        if guarded & set(vals) and not self.env.su:
            raise UserError(self.env._("The project stage changes only through its own buttons."))
        if 'account_id' in vals and not self.env.su and any(
                p.sudo().account_id.id != vals['account_id'] for p in self.filtered('is_construction')):
            raise UserError(self.env._("The cost centre of a construction project is its own and does not change."))
        if 'is_construction' in vals and not vals['is_construction'] and self.sudo().nc_contract_ids:
            raise UserError(self.env._("A project with contracts stays a construction project."))
        if 'company_id' in vals and any(p.company_id.id != vals['company_id'] and p.sudo().nc_contract_ids
                                        for p in self):
            raise UserError(self.env._("A project with contracts keeps its company."))
        result = super().write(vals)
        if vals.get('is_construction'):
            for project in self.filtered(lambda p: not p.company_id):
                project.company_id = self.env.company
            self.filtered(lambda p: not p.account_id).sudo()._create_analytic_account()
        return result

    @api.constrains('company_id', 'partner_id', 'is_construction')
    def _check_nc_partner(self):
        """Odoo checks it only where Sales is installed."""
        for project in self.filtered('is_construction'):
            owner = project.partner_id.sudo().company_id
            if owner and owner != project.company_id:
                raise ValidationError(self.env._("The project and its customer belong to the same company."))

    @api.constrains('company_id', 'is_construction')
    def _check_nc_company(self):
        for project in self.filtered('is_construction'):
            if not project.company_id:
                raise ValidationError(self.env._("A construction project belongs to one company."))
            if any(c.company_id != project.company_id for c in project.sudo().nc_contract_ids):
                raise ValidationError(self.env._("The project has contracts of another company."))

    @api.constrains('account_id', 'is_construction')
    def _check_nc_cost_centre(self):
        for project in self.sudo().filtered(lambda p: p.is_construction and p.account_id):
            if self.sudo().with_context(active_test=False).search_count(
                    [('account_id', '=', project.account_id.id), ('id', '!=', project.id)], limit=1):
                raise ValidationError(self.env._("A construction project needs a cost centre of its own."))

    # ------------------------------------------------------------------ stages
    def _nc_require_manager(self):
        self.check_access('write')
        if not self.env.su and not self.env.user.has_group('ncollection_construction.group_project_manager'):
            raise UserError(self.env._("Only the project manager changes the project stage."))

    def action_nc_start(self):
        self._nc_require_manager()
        for project in self:
            if not project.sudo().nc_contract_ids.filtered(lambda c: c._is_live()):
                raise UserError(self.env._("Approve the contract before the work starts."))
            project.sudo().write({'nc_stage': 'execution', 'nc_baseline_start': project.date_start,
                                  'nc_baseline_end': project.date})

    def action_nc_handover(self):
        self._nc_require_manager()
        self.sudo().write({'nc_stage': 'handover'})

    def _nc_open_points(self):
        """What still has to be settled before the project closes, in the reader's words."""
        self.ensure_one()
        project, points = self.sudo(), []
        for contract in project.nc_contract_ids.filtered(lambda c: c.state not in ('closed', 'cancelled', 'rejected')):
            points.append(self.env._("Contract %s is not closed", contract.name))
        for model, label in (('ncr', self.env._("Open non-conformance %s")),):
            for doc in self.env['ncollection.construction.%s' % model].sudo().search(
                    [('project_id', '=', project.id), ('state', '!=', 'closed')]):
                points.append(label % doc.name)
        for custody in self.env['ncollection.construction.custody'].sudo().search(
                [('project_id', '=', project.id), ('state', 'not in', ('closed', 'cancelled', 'rejected'))]):
            points.append(self.env._("Custody %s is not settled", custody.name))
        for request in self.env['ncollection.construction.payment.request'].sudo().search(
                [('project_id', '=', project.id), ('state', 'in', ('submitted', 'approved'))]
        ).filtered(lambda r: r.status != 'paid'):
            points.append(self.env._("Payment request %s is open", request.name))
        return points

    def action_nc_close(self):
        self._nc_require_manager()
        for project in self:
            points = project._nc_open_points()
            if points:
                raise UserError(self.env._("Settle these before closing:\n%s", '\n'.join(points)))
            project.sudo().write({'nc_stage': 'closed'})

    def action_nc_reopen(self):
        if not self.env.user.has_group('ncollection_construction.group_manager'):
            raise UserError(self.env._("Only a Construction Manager reopens a project."))
        self.check_access('write')
        self.sudo().write({'nc_stage': 'execution'})

    # ------------------------------------------------------------------ navigation
    def _nc_open(self, model, name, domain=None, context=None):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': name, 'view_mode': 'list,form',
                'res_model': 'ncollection.construction.%s' % model,
                'domain': [('project_id', '=', self.id)] + (domain or []),
                'context': {'default_project_id': self.id, **(context or {})}}

    def action_nc_contracts(self):
        return self._nc_open('contract', self.env._('Contracts'))

    def action_nc_boqs(self):
        return self._nc_open('boq', self.env._('Bills of quantities'), [('is_template', '=', False)])

    def action_nc_certificates(self):
        return self._nc_open('certificate', self.env._('Owner certificates'), [('direction', '=', 'owner')])

    def action_nc_subcertificates(self):
        return self._nc_open('certificate', self.env._('Subcontract certificates'),
                             [('direction', '=', 'subcontract')])

    def action_nc_measurements(self):
        return self._nc_open('measurement', self.env._('Site measurements'))

    def action_nc_variations(self):
        return self._nc_open('variation', self.env._('Variations'))

    def action_nc_materials(self):
        return self._nc_open('material.request', self.env._('Material requests'))

    def action_nc_expenses(self):
        return self._nc_open('expense', self.env._('Site expenses'))

    def action_nc_custodies(self):
        return self._nc_open('custody', self.env._('Custodies'))

    def action_nc_payments(self):
        return self._nc_open('payment.request', self.env._('Payment requests'))

    def action_nc_inspections(self):
        return self._nc_open('inspection', self.env._('Inspections'))

    def action_nc_report(self):
        self.ensure_one()
        return {'type': 'ir.actions.client', 'tag': 'ncollection_construction.report', 'name': self.env._('Reports'),
                'params': {'kind': 'progress', 'project_ids': self.ids}}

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
