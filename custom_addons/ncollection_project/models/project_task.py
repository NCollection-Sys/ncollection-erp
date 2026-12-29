# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ProjectTask(models.Model):
    _inherit = 'project.task'

    planned_date_begin = fields.Datetime(
        string='Planned Start', index=True, tracking=True, copy=False,
        help="When the work is planned to begin. With the deadline it places the task on the schedule.")

    @api.constrains('planned_date_begin', 'date_deadline')
    def _check_nc_planned_dates(self):
        for task in self:
            if task.planned_date_begin and task.date_deadline and task.planned_date_begin > task.date_deadline:
                raise ValidationError(self.env._(
                    "“%s” is planned to start after its deadline.", task.display_name))
