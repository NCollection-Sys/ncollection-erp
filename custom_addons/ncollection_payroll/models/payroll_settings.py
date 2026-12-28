# -*- coding: utf-8 -*-
"""Payroll > Configuration > Payroll Settings.

The payroll fields live on res.company, which only a system administrator may write: the people who run payroll in a
tenant (payroll managers) could therefore not choose the salary journal or enter the WPS data. This screen writes a
FIXED list of payroll fields of the CURRENT company for a payroll manager, and nothing else."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError


class PayrollSettings(models.TransientModel):
    _name = 'ncollection.payroll.settings'
    _description = 'Payroll Settings'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    nc_payroll_journal_id = fields.Many2one('account.journal', string='Salary journal',
                                            domain="[('type', '=', 'general'), ('company_id', '=', company_id)]")
    nc_payroll_month_days = fields.Float(string='Days in a payroll month',
                                         help="Divisor for the daily wage (unpaid leave, hourly rate).")
    nc_payroll_day_hours = fields.Float(string='Hours in a working day')
    nc_overtime_source = fields.Selection(
        [('company', 'Rates set here'), ('law', "The country's legal parameters")], string='Overtime rates',
        required=True, default='company')
    nc_overtime_rate = fields.Float(string='Overtime multiplier')
    nc_overtime_night_rate = fields.Float(string='Night overtime multiplier',
                                          help="0 = the same as the normal overtime multiplier.")
    nc_overtime_rest_rate = fields.Float(string='Rest day and public holiday multiplier',
                                         help="0 = the same as the normal overtime multiplier.")
    nc_night_from = fields.Float(string='Night starts at')
    nc_night_to = fields.Float(string='Night ends at')

    @api.model
    def _nc_setting_fields(self):
        """The res.company fields this screen may write; a localization adds its own."""
        return ['nc_payroll_journal_id', 'nc_payroll_month_days', 'nc_payroll_day_hours', 'nc_overtime_source',
                'nc_overtime_rate', 'nc_overtime_night_rate', 'nc_overtime_rest_rate', 'nc_night_from', 'nc_night_to']

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        company = self.env.company.sudo()
        for name in self._nc_setting_fields():
            if name in fields_list:
                value = company[name]
                values[name] = value.id if isinstance(value, models.BaseModel) else value
        return values

    def action_save(self):
        self.ensure_one()
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager changes the payroll settings."))
        company = self.company_id
        if company not in self.env.companies:
            raise AccessError(self.env._("These settings belong to another company."))
        journal = self.nc_payroll_journal_id.sudo()
        if journal and (journal.company_id != company or journal.type != 'general'):
            raise ValidationError(self.env._("The salary journal is a general journal of this company."))
        if self.nc_payroll_month_days <= 0 or self.nc_payroll_day_hours <= 0:
            raise ValidationError(self.env._("The days of a month and the hours of a day are more than zero."))
        values = {name: self._fields[name].convert_to_write(self[name], self) for name in self._nc_setting_fields()}
        changed = {name: value for name, value in values.items()
                   if company.sudo()._fields[name].convert_to_write(company.sudo()[name], company) != value}
        if changed:
            company.sudo().write(changed)
        return {'type': 'ir.actions.act_window_close'}
