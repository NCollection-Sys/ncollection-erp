# -*- coding: utf-8 -*-
from odoo import api, fields, models

from .ir_ui_view import GANTT


class IrActionsActWindowView(models.Model):
    _inherit = 'ir.actions.act_window.view'

    view_mode = fields.Selection(selection_add=[(GANTT, 'Gantt')], ondelete={GANTT: 'cascade'})


class IrActionsActWindow(models.Model):
    _inherit = 'ir.actions.act_window'

    @api.depends('res_model')
    def _compute_views(self):
        """Every list of tasks that offers a calendar offers the schedule beside it: Odoo has a dozen such actions, and
        naming each one here would miss the next."""
        super()._compute_views()
        for action in self:
            modes = [mode for _view, mode in action.views]
            if action.res_model == 'project.task' and 'calendar' in modes and GANTT not in modes:
                views = list(action.views)
                views.insert(modes.index('calendar') + 1, (False, GANTT))
                action.views = views
