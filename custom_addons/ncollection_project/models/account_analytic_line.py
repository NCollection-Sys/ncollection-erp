# -*- coding: utf-8 -*-
"""Validating timesheets: an approver confirms the hours, and confirmed hours no longer change until an approver
takes the validation back. Enforced here, not in the views: every way of writing a timesheet passes through."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

_APPROVER = 'hr_timesheet.group_hr_timesheet_approver'
# What was confirmed. Anything else (an invoice link, an analytic plan) may still be set by the flows that own it.
_CONFIRMED = frozenset({'unit_amount', 'date', 'employee_id', 'user_id', 'project_id', 'task_id', 'name'})


class AccountAnalyticLine(models.Model):
    _inherit = 'account.analytic.line'

    nc_validated = fields.Boolean(string='Validated', copy=False, index=True, readonly=True)
    nc_validated_by = fields.Many2one('res.users', string='Validated By', copy=False, readonly=True)

    def _is_readonly(self):
        return self.nc_validated or super()._is_readonly()

    @api.depends('nc_validated')
    def _compute_readonly_timesheet(self):
        super()._compute_readonly_timesheet()

    def _nc_check_open(self):
        if any(line.project_id and line.nc_validated for line in self):
            raise UserError(self.env._(
                "These hours are validated and can no longer be changed. Ask a timesheet approver "
                "to reset them first."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('nc_validated') or vals.get('nc_validated_by'):
                raise AccessError(self.env._("Timesheets are validated with the Validate button."))
        # stated, so that a default from the browser's context cannot say otherwise
        return super().create([dict(vals, nc_validated=False, nc_validated_by=False) for vals in vals_list])

    def write(self, vals):
        if {'nc_validated', 'nc_validated_by'} & vals.keys():
            if not self.env.su:
                raise AccessError(self.env._("Timesheets are validated with the Validate button."))
        elif _CONFIRMED & vals.keys():
            self._nc_check_open()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_nc_validated(self):
        self._nc_check_open()

    def _nc_set_validated(self, validated):
        if not self.env.user.has_group(_APPROVER):
            raise AccessError(self.env._("Only a timesheet approver can validate or reset hours."))
        lines = self.filtered(lambda line: line.project_id and line.nc_validated != validated)
        lines.check_access('write')
        lines.sudo().write({'nc_validated': validated, 'nc_validated_by': self.env.uid if validated else False})
        if not lines:
            message = self.env._("Nothing to do: the selected hours are already in that state.")
        elif validated:
            message = self.env._("%s timesheets validated.", len(lines))
        else:
            message = self.env._("%s timesheets reset.", len(lines))
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success' if lines else 'warning', 'message': message,
                       'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def action_nc_validate(self):
        return self._nc_set_validated(True)

    def action_nc_reset_validation(self):
        return self._nc_set_validated(False)
