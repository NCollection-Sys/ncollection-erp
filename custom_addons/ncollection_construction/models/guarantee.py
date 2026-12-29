# -*- coding: utf-8 -*-
"""Bank guarantees and insurance policies of a project: what was given or received, until when, and who follows it.

It follows Odoo's own pattern for a dated contract (Fleet): a record with a start, an end and a responsible person, a
status that expires by itself, and an activity for that person before the end. It is a register, not accounting: no
entry is made from it, and the bank's charges or a cash margin are booked like any other bill or payment."""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

KINDS = [('bid', 'Bid bond'), ('performance', 'Performance guarantee'), ('advance', 'Advance payment guarantee'),
         ('retention', 'Retention guarantee'), ('maintenance', 'Maintenance guarantee'),
         ('insurance_works', 'Contractor all risks insurance'), ('insurance_liability', 'Third party insurance'),
         ('insurance_workers', 'Workers insurance'), ('other', 'Other')]
OVER = ('released', 'called', 'cancelled')


class ConstructionGuarantee(models.Model):
    _name = 'ncollection.construction.guarantee'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ncollection.construction.guard']
    _description = 'Guarantee or insurance'
    _order = 'date_end, id'
    _check_company_auto = True

    name = fields.Char(string='Number', required=True, tracking=True, copy=False)
    kind = fields.Selection(KINDS, string='Type', required=True, default='performance', tracking=True)
    side = fields.Selection([('given', 'Given by us'), ('received', 'Received by us')], required=True,
                            compute='_compute_side', store=True, readonly=False, precompute=True)
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 compute='_compute_project_id', store=True, readonly=False, precompute=True,
                                 domain=[('is_construction', '=', True)])
    contract_id = fields.Many2one('ncollection.construction.contract', index=True, ondelete='restrict',
                                  domain="[('project_id', '=?', project_id)]",
                                  help="Empty for a bid bond, or a policy that covers the whole project.")
    company_id = fields.Many2one(related='project_id.company_id', store=True, index=True)
    currency_id = fields.Many2one('res.currency', required=True, default=lambda self: self.env.company.currency_id)
    issuer_id = fields.Many2one('res.partner', string='Bank or insurer', required=True, ondelete='restrict',
                                check_company=True)
    amount = fields.Monetary(tracking=True, groups='ncollection_construction.group_price')
    date_start = fields.Date(string='Start', required=True, default=fields.Date.context_today)
    date_end = fields.Date(string='Valid until', required=True, tracking=True)
    alert_days = fields.Integer(string='Remind before (days)', default=30)
    user_id = fields.Many2one('res.users', string='Responsible', default=lambda self: self.env.user, tracking=True,
                              domain=[('share', '=', False)])
    reminded = fields.Boolean(readonly=True, copy=False,
                              help="One reminder for each end date, even once it is marked as done.")
    note = fields.Text(string='Notes')
    state = fields.Selection([('running', 'Running'), ('expired', 'Expired'), ('released', 'Released'),
                              ('called', 'Called'), ('cancelled', 'Cancelled')],
                             default='running', required=True, readonly=True, copy=False, tracking=True)

    _dates = models.Constraint('CHECK(date_end >= date_start)', 'The end is before the start.')
    _amount_positive = models.Constraint('CHECK(amount IS NULL OR amount >= 0)',
                                         'Amounts are entered as positive figures.')
    _alert_range = models.Constraint('CHECK(alert_days >= 0)', 'The reminder is a number of days before the end.')

    @api.depends('contract_id')
    def _compute_side(self):
        for record in self:
            if record.contract_id:
                record.side = 'received' if record.contract_id.direction == 'subcontract' else 'given'
            else:
                record.side = record.side or 'given'

    @api.depends('contract_id')
    def _compute_project_id(self):
        for record in self:
            record.project_id = record.contract_id.project_id or record.project_id

    @api.onchange('contract_id')
    def _onchange_contract_id(self):
        if self.contract_id:
            self.currency_id = self.contract_id.currency_id

    @api.constrains('project_id', 'contract_id')
    def _check_project(self):
        for record in self.sudo():
            if not record.project_id.is_construction:
                raise ValidationError(self.env._("Choose a construction project."))
            if record.contract_id and record.contract_id.project_id != record.project_id:
                raise ValidationError(self.env._("%s belongs to another project.", record.contract_id.display_name))

    def write(self, vals):
        moved = 'date_end' in vals or 'alert_days' in vals or 'user_id' in vals
        result = super().write(vals)
        if moved:       # extended, or somebody else follows it: the reminder starts again from the new date
            self.sudo()._reminders().unlink()
            self.sudo().reminded = False
            self.sudo()._follow_dates()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_followed(self):
        if self.filtered(lambda r: r.state != 'cancelled'):
            raise UserError(self.env._("Cancel it first."))

    # ------------------------------------------------------------------ status
    def _finish(self, state):
        self.check_access('write')
        for record in self:
            if record.state in OVER:
                raise UserError(self.env._("%s is already finished.", record.display_name))
        self.sudo().state = state
        self.sudo()._reminders().unlink()

    def action_release(self):
        self._finish('released')

    def action_call(self):
        self._finish('called')

    def action_cancel(self):
        self._finish('cancelled')

    def action_reopen(self):
        self.check_access('write')
        self.sudo().filtered(lambda r: r.state in OVER).write({'state': 'running', 'reminded': False})
        self.sudo()._follow_dates()

    def _reminders(self):
        activity_type = self.env.ref('ncollection_construction.activity_guarantee')
        return self.activity_ids.filtered(lambda a: a.activity_type_id == activity_type)

    def _follow_dates(self):
        """The status by the date, and one activity for the responsible person once the end is near."""
        for record in self.filtered(lambda r: r.state not in OVER):
            today = fields.Date.context_today(record)
            state = 'expired' if record.date_end < today else 'running'
            if record.state != state:
                record.state = state
            person = record.user_id
            near = record.date_end - timedelta(days=record.alert_days) <= today
            if not near or record.reminded or not person.active:
                continue
            theirs = record.with_user(person).with_context(allowed_company_ids=person.company_ids.ids)
            if not theirs.has_access('read'):
                continue        # left the team: an activity they cannot open would help nobody
            record.activity_schedule('ncollection_construction.activity_guarantee', date_deadline=record.date_end,
                                     user_id=person.id)
            record.reminded = True

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.sudo()._follow_dates()
        return records

    @api.model
    def _cron_follow_dates(self):
        self.sudo().search([('state', 'not in', OVER)])._follow_dates()


class ProjectUpdate(models.Model):
    _inherit = 'project.update'

    @api.model
    def _build_description(self, project):
        """A construction project's update starts empty: Odoo's summary would copy the project's profitability into a
        text the whole site team reads."""
        return False if project.is_construction else super()._build_description(project)


class ProjectProject(models.Model):
    _inherit = 'project.project'

    nc_guarantee_count = fields.Integer(compute='_compute_nc_site_counts')
    nc_update_count = fields.Integer(compute='_compute_nc_site_counts')

    def _compute_nc_site_counts(self):
        guarantees = dict(self.env['ncollection.construction.guarantee']._read_group(
            [('project_id', 'in', self.ids)], ['project_id'], ['__count']))
        updates = dict(self.env['project.update']._read_group(
            [('project_id', 'in', self.ids)], ['project_id'], ['__count']))
        for project in self:
            project.nc_guarantee_count = guarantees.get(project, 0)
            project.nc_update_count = updates.get(project, 0)

    def action_nc_guarantees(self):
        return self._nc_open('guarantee', self.env._('Guarantees and insurance'))

    def action_nc_updates(self):
        """The site diary: Odoo's own project updates."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('ncollection_construction.action_site_update')
        action['domain'] = [('project_id', '=', self.id)]
        action['context'] = {'default_project_id': self.id}
        return action
