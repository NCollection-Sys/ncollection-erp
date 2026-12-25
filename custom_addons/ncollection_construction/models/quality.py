# -*- coding: utf-8 -*-
"""Inspection and test plans, inspections, non-conformances.

An inspection copies its checks from ONE approved version of a plan and keeps pointing at it: a later version of the
plan never rewrites what was checked. A decision is final; a second look is a new inspection linked to the first."""
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

SUBJECTS = [('work', 'Work'), ('material', 'Material')]


class ConstructionItp(models.Model):
    _name = 'ncollection.construction.itp'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Inspection and test plan'
    _order = 'project_id, code, version desc'

    name = fields.Char(required=True)
    code = fields.Char(required=True)
    version = fields.Integer(default=1, readonly=True, copy=False)
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    specification = fields.Char(string='Specification reference')
    specification_revision = fields.Char(string='Specification revision')
    consultant_id = fields.Many2one(related='project_id.nc_consultant_id')
    previous_id = fields.Many2one('ncollection.construction.itp', readonly=True, copy=False)
    check_ids = fields.One2many('ncollection.construction.itp.check', 'itp_id', string='Checks', copy=True)

    _own_defaults = frozenset({'version'})
    _version_unique = models.Constraint('unique(project_id, code, version)',
                                        'This version of the plan already exists.')
    _nc_report = 'ncollection_construction.report_itp'

    @api.depends('code', 'name', 'version')
    def _compute_display_name(self):
        for plan in self:
            plan.display_name = '%s v%s %s' % (plan.code or '', plan.version, plan.name or '')

    def _check_ready(self):
        if not self.check_ids:
            raise UserError(self.env._("The plan has no checks."))

    def action_new_version(self):
        self.ensure_one()
        self.check_access('write')
        new = self.copy()
        new.sudo().previous_id = self
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id, 'view_mode': 'form'}

    @api.model_create_multi
    def create(self, vals_list):
        plans = self.browse()
        for vals in vals_list:      # one by one: the unique key is checked on insert
            latest = self.sudo().search([('project_id', '=', vals.get('project_id')), ('code', '=', vals.get('code'))],
                                        order='version desc', limit=1)
            plans |= super(ConstructionItp,
                           self.with_context(default_version=(latest.version or 0) + 1)).create([vals])
        return plans.with_env(self.env)

    def _nc_print_kind_label(self):
        return self.env._('Inspection and test plan')


class ConstructionItpCheck(models.Model):
    _name = 'ncollection.construction.itp.check'
    _inherit = 'ncollection.construction.line'
    _description = 'Planned check'
    _order = 'itp_id, sequence, id'
    _document_field = 'itp_id'

    itp_id = fields.Many2one('ncollection.construction.itp', required=True, index=True, ondelete='cascade')
    project_id = fields.Many2one(related='itp_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='itp_id.company_id', store=True)
    sequence = fields.Integer(default=10)
    code = fields.Char(required=True)
    name = fields.Char(string='Check', required=True)
    criteria = fields.Char(string='Acceptance criteria')
    point = fields.Selection([('review', 'Review'), ('witness', 'Witness'), ('hold', 'Hold')],
                             default='review', required=True)

    _code_unique = models.Constraint('unique(itp_id, code)', 'This check code is already used in the plan.')


class ConstructionInspection(models.Model):
    _name = 'ncollection.construction.inspection'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ncollection.construction.lock',
                'ncollection.construction.guard', 'ncollection.construction.printable', 'nc.document.print.mixin',
                'nc.attachment.mixin']
    _description = 'Inspection'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    subject = fields.Selection(SUBJECTS, required=True, default='work')
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    scope = fields.Selection([('activity', 'Activity'), ('phase', 'Phase'), ('item', 'Work item')], required=True,
                             default='item', string='Inspected')
    task_id = fields.Many2one('project.task', string='Activity', domain="[('project_id', '=', project_id)]")
    milestone_id = fields.Many2one('project.milestone', string='Phase', domain="[('project_id', '=', project_id)]")
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item', index=True, ondelete='restrict',
                              domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    product_id = fields.Many2one('product.product', string='Material')
    location = fields.Char(string='Place on site')
    itp_id = fields.Many2one('ncollection.construction.itp', string='Plan', ondelete='restrict',
                             domain="[('project_id', '=', project_id), ('state', '=', 'approved')]")
    check_ids = fields.One2many('ncollection.construction.inspection.check', 'inspection_id', string='Checks')
    date = fields.Date(string='Requested for', default=fields.Date.context_today, required=True)
    requested_by_id = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True, copy=False)
    inspector_id = fields.Many2one('res.users', readonly=True, copy=False)
    decided_on = fields.Datetime(readonly=True, copy=False)
    consultant_decision = fields.Selection([('approved', 'Approved'), ('noted', 'Approved with notes'),
                                            ('rejected', 'Rejected')], copy=False)
    consultant_reference = fields.Char(copy=False)
    note = fields.Text()
    state = fields.Selection([('draft', 'Requested'), ('passed', 'Passed'), ('failed', 'Failed'),
                              ('cancelled', 'Cancelled')], default='draft', required=True, readonly=True, copy=False,
                             tracking=True, index=True)
    reinspection_of_id = fields.Many2one('ncollection.construction.inspection', readonly=True, copy=False)
    ncr_ids = fields.One2many('ncollection.construction.ncr', 'inspection_id', string='Non-conformances')

    _nc_report = 'ncollection_construction.report_inspection'

    @api.model_create_multi
    def create(self, vals_list):
        inspections = super().create(vals_list)
        for inspection in inspections:
            if inspection.state != 'draft' and not self.env.su:
                raise AccessError(self.env._("A document starts as a draft."))
            inspection.sudo().name = self.env['ir.sequence'].with_company(inspection.company_id).next_by_code(
                'ncollection.construction.inspection') or '/'
            if inspection.itp_id and not inspection.check_ids:
                inspection._load_checks()
        return inspections

    def write(self, vals):
        if not self.env.su:
            if {'state', 'inspector_id', 'decided_on', 'reinspection_of_id'} & set(vals):
                raise AccessError(self.env._("The status changes only through its own buttons."))
            own = {n for n in vals if n in self._fields and not n.startswith(('message_', 'activity_'))}
            if own and any(i.state != 'draft' for i in self):
                raise UserError(self.env._("A decided inspection cannot be changed. Request another inspection."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_requested(self):
        if any(i.state in ('passed', 'failed') for i in self):
            raise UserError(self.env._("A decided inspection cannot be deleted."))

    @api.constrains('scope', 'task_id', 'milestone_id', 'item_id', 'project_id', 'itp_id')
    def _check_scope(self):
        for inspection in self:
            target = {'activity': inspection.task_id, 'phase': inspection.milestone_id,
                      'item': inspection.item_id}[inspection.scope]
            if not target:
                raise ValidationError(self.env._("Choose what is inspected."))
            for record in (inspection.task_id, inspection.milestone_id, inspection.item_id, inspection.itp_id):
                if record and record.project_id != inspection.project_id:
                    raise ValidationError(self.env._("%s belongs to another project.", record.display_name))
            if inspection.itp_id and inspection.itp_id.state != 'approved' and inspection.state == 'draft':
                raise ValidationError(self.env._("Use an approved version of the plan."))

    def _load_checks(self):
        self.ensure_one()
        self.check_ids = [Command.clear()] + [Command.create({
            'code': check.code, 'name': check.name, 'criteria': check.criteria, 'point': check.point})
            for check in self.itp_id.check_ids]

    def action_load_checks(self):
        for inspection in self:
            if not inspection.itp_id:
                raise UserError(self.env._("Choose the plan first."))
            inspection._load_checks()

    def action_decide(self):
        """Passed when every check passed or does not apply. The inspector is not whoever asked for the inspection."""
        if not self.env.su and not self.env.user.has_group('ncollection_construction.group_quality'):
            raise AccessError(self.env._("Only a Quality Engineer decides an inspection."))
        for inspection in self:
            inspection.check_access('write')
            inspection.sudo()._construction_lock()
            if inspection.state != 'draft':
                raise UserError(self.env._("This inspection was already decided."))
            if inspection.company_id.sudo().nc_construction_segregation \
                    and inspection.requested_by_id == self.env.user:
                raise AccessError(self.env._("Whoever requested an inspection does not decide it."))
            if not inspection.check_ids or any(not c.result for c in inspection.check_ids):
                raise UserError(self.env._("Record the result of every check first."))
            failed = inspection.check_ids.filtered(lambda c: c.result == 'fail')
            if any(not (c.note or '').strip() for c in failed):
                raise UserError(self.env._("Write what failed."))
            bad = failed or inspection.consultant_decision == 'rejected'
            inspection.sudo().write({'state': 'failed' if bad else 'passed', 'inspector_id': self.env.user.id,
                                     'decided_on': fields.Datetime.now()})
        return True

    def action_cancel(self):
        self.check_access('write')
        if any(i.state != 'draft' for i in self):
            raise UserError(self.env._("A decided inspection cannot be changed. Request another inspection."))
        self.sudo().state = 'cancelled'

    def action_reinspect(self):
        self.ensure_one()
        if self.state != 'failed':
            raise UserError(self.env._("Only a failed inspection is inspected again."))
        new = self.copy({'date': fields.Date.context_today(self), 'note': False})
        new.sudo().reinspection_of_id = self
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id, 'view_mode': 'form'}

    def action_open_ncr(self):
        self.ensure_one()
        if self.state != 'failed':
            raise UserError(self.env._("A non-conformance starts from a failed inspection."))
        return {'type': 'ir.actions.act_window', 'res_model': 'ncollection.construction.ncr', 'view_mode': 'form',
                'context': {'default_project_id': self.project_id.id, 'default_inspection_id': self.id,
                            'default_name': '; '.join(
                                self.check_ids.filtered(lambda c: c.result == 'fail').mapped('name'))}}

    @api.model
    def _require_passed(self, item):
        """The gate: the LATEST decision on the item is what counts."""
        last = self.sudo().search([('item_id', '=', (item.source_item_id or item).id),
                                   ('state', 'in', ('passed', 'failed')),
                                   ('subject', '=', 'work')], order='decided_on desc, id desc', limit=1)
        if last.state != 'passed':
            raise UserError(self.env._("%s: no passed inspection, so the work cannot be accepted.", item.display_name))

    def _nc_print_kind_label(self):
        return self.env._('Inspection')


class ConstructionInspectionCheck(models.Model):
    _name = 'ncollection.construction.inspection.check'
    _description = 'Inspection check'
    _order = 'inspection_id, id'

    inspection_id = fields.Many2one('ncollection.construction.inspection', required=True, index=True,
                                    ondelete='cascade')
    project_id = fields.Many2one(related='inspection_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='inspection_id.company_id', store=True)
    code = fields.Char(required=True)
    name = fields.Char(string='Check', required=True)
    criteria = fields.Char(string='Acceptance criteria')
    point = fields.Selection([('review', 'Review'), ('witness', 'Witness'), ('hold', 'Hold')], default='review')
    result = fields.Selection([('pass', 'Pass'), ('fail', 'Fail'), ('na', 'Not applicable')])
    measured = fields.Char(string='Measured value')
    note = fields.Char()

    def _require_open(self):
        if not self.env.su and any(c.inspection_id.state != 'draft' for c in self):
            raise UserError(self.env._("A decided inspection cannot be changed. Request another inspection."))

    @api.model_create_multi
    def create(self, vals_list):
        checks = super().create(vals_list)
        checks._require_open()
        return checks

    def write(self, vals):
        self._require_open()
        result = super().write(vals)
        self._require_open()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_open(self):
        self._require_open()


class ConstructionNcr(models.Model):
    _name = 'ncollection.construction.ncr'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ncollection.construction.guard',
                'ncollection.construction.printable', 'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Non-conformance report'
    _order = 'date desc, id desc'

    number = fields.Char(readonly=True, copy=False, default='/')
    name = fields.Char(string='What is wrong', required=True)
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    inspection_id = fields.Many2one('ncollection.construction.inspection', index=True, ondelete='restrict',
                                    domain="[('project_id', '=', project_id), ('state', '=', 'failed')]")
    item_id = fields.Many2one(related='inspection_id.item_id', store=True)
    date = fields.Date(default=fields.Date.context_today, required=True)
    due_date = fields.Date()
    severity = fields.Selection([('minor', 'Minor'), ('major', 'Major'), ('critical', 'Critical')], default='minor',
                                required=True)
    responsible_id = fields.Many2one('res.users', default=lambda self: self.env.user)
    root_cause = fields.Text()
    corrective_action = fields.Text()
    corrective_done = fields.Date(string='Corrected on')
    preventive_action = fields.Text()
    preventive_done = fields.Date(string='Prevention in place on')
    done_by_id = fields.Many2one('res.users', string='Action recorded by', readonly=True, copy=False)
    verified_by_id = fields.Many2one('res.users', readonly=True, copy=False)
    closed_on = fields.Date(readonly=True, copy=False)
    state = fields.Selection([('open', 'Open'), ('done', 'Action done'), ('closed', 'Closed')], default='open',
                             required=True, readonly=True, copy=False, tracking=True, index=True)

    _nc_report = 'ncollection_construction.report_ncr'

    @api.depends('number', 'name')
    def _compute_display_name(self):
        for ncr in self:
            ncr.display_name = '%s %s' % (ncr.number or '', ncr.name or '')

    @api.model_create_multi
    def create(self, vals_list):
        reports = super().create(vals_list)
        for report in reports:
            if report.state != 'open' and not self.env.su:
                raise AccessError(self.env._("A document starts as a draft."))
            report.sudo().number = self.env['ir.sequence'].with_company(report.company_id).next_by_code(
                'ncollection.construction.ncr') or '/'
        return reports

    def write(self, vals):
        if not self.env.su:
            if {'state', 'verified_by_id', 'closed_on'} & set(vals):
                raise AccessError(self.env._("The status changes only through its own buttons."))
            own = {n for n in vals if n in self._fields and not n.startswith(('message_', 'activity_'))}
            if own and any(r.state == 'closed' for r in self):
                raise UserError(self.env._("A closed non-conformance cannot be changed."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_never(self):
        raise UserError(self.env._("A non-conformance is closed, not deleted."))

    @api.constrains('inspection_id', 'project_id')
    def _check_inspection(self):
        for report in self.filtered('inspection_id'):
            if report.inspection_id.project_id != report.project_id:
                raise ValidationError(self.env._("%s belongs to another project.", report.inspection_id.display_name))

    def action_done(self):
        self.check_access('write')
        for report in self:
            if report.state != 'open':
                raise UserError(self.env._("This non-conformance is not open."))
            if not ((report.corrective_action or '').strip() and (report.preventive_action or '').strip()
                    and report.corrective_done and report.preventive_done):
                raise UserError(self.env._("Record the corrective and the preventive action, and when each was done."))
            report.sudo().write({'state': 'done', 'done_by_id': self.env.user.id})
            report.sudo().message_post(body=self.env._("Action done by %s", self.env.user.name))

    def action_close(self):
        """Somebody from quality verifies; when an inspection failed, a passed re-inspection is the proof."""
        if not self.env.su and not self.env.user.has_group('ncollection_construction.group_quality'):
            raise AccessError(self.env._("Only a Quality Engineer closes a non-conformance."))
        for report in self:
            report.check_access('write')
            if report.state != 'done':
                raise UserError(self.env._("Record the corrective and the preventive action, and when each was done."))
            if report.company_id.sudo().nc_construction_segregation \
                    and self.env.user in (report.responsible_id, report.done_by_id):
                raise AccessError(self.env._("Whoever carried out the action does not verify it."))
            if report.inspection_id and 'passed' not in report._later_inspections().mapped('state'):
                raise UserError(self.env._("The failed work has not passed a new inspection yet."))
            report.sudo().write({'state': 'closed', 'verified_by_id': self.env.user.id,
                                 'closed_on': fields.Date.context_today(self)})

    def _later_inspections(self):
        """Every re-inspection that descends from the failed one."""
        Inspection = self.env['ncollection.construction.inspection'].sudo()
        found, wave = Inspection, self.inspection_id.sudo()
        while wave:
            wave = Inspection.search([('reinspection_of_id', 'in', wave.ids)]) - found
            found |= wave
        return found

    def _nc_print_kind_label(self):
        return self.env._('Non-conformance report')
