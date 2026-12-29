# -*- coding: utf-8 -*-
"""Dated payroll parameters (rates, thresholds, bands) - the ONLY place a localization number lives.

Rules never hard-code a legal figure: they read ``payroll.param('EG_SI_MAX')`` for the payslip's period. Every value
carries its legal source and a VERIFIED flag. A batch whose payslips used an unverified value cannot be approved
(``hr.payslip.run.action_nc_approve``): a figure taken from a secondary source never reaches a posted salary entry
until a payroll manager has checked it against the official text. Nothing here claims legal compliance.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, RedirectWarning, UserError


class PayrollParameter(models.Model):
    _name = 'ncollection.payroll.parameter'
    _description = 'Payroll parameter (dated, sourced)'
    _order = 'country_code, code, date_from desc'

    country_code = fields.Char(required=True, index=True, help="ISO country code, e.g. AE, EG.")
    code = fields.Char(required=True, index=True)
    name = fields.Char(required=True, translate=True)
    value = fields.Float(required=True, digits=(16, 6))
    date_from = fields.Date(required=True)
    source = fields.Text(help="The legal text this value comes from (law, article, resolution, gazette date).")
    verified = fields.Boolean(readonly=True, copy=False,
                              help="Checked by a payroll manager against the official text.")
    verified_by = fields.Many2one('res.users', readonly=True, copy=False)
    verified_on = fields.Datetime(readonly=True, copy=False)
    value_set_by = fields.Many2one('res.users', readonly=True, copy=False, string='Value entered by')

    _code_date_unique = models.Constraint('unique(country_code, code, date_from)',
                                          'One value per parameter and start date.')

    _NC_PROTECTED = ('verified', 'verified_by', 'verified_on', 'value_set_by')

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_refuse_protected(vals_list)
        vals_list = [dict(vals, value_set_by=self.env.uid) for vals in vals_list]
        return super().create(vals_list)

    def write(self, vals):
        self._nc_refuse_protected([vals])
        if {'value', 'date_from', 'code', 'country_code'} & set(vals):
            # a changed value is checked again, by someone else
            vals = dict(vals, verified=False, verified_by=False, verified_on=False, value_set_by=self.env.uid)
        return super().write(vals)

    def _nc_refuse_protected(self, vals_list):
        if not self.env.su and any(set(self._NC_PROTECTED) & set(vals) for vals in vals_list):
            raise AccessError(self.env._("A parameter is verified by its Mark verified action only."))

    def action_verify(self):
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager can verify a payroll parameter."))
        todo = self.filtered(lambda p: not p.verified)
        missing = todo.filtered(lambda p: not (p.source or '').strip())
        if missing:
            raise UserError(self.env._("Record the legal source first: %s", ', '.join(missing.mapped('code'))))
        if self.env.company.nc_payroll_second_approver and not self.env.su \
                and todo.filtered(lambda p: p.value_set_by == self.env.user):
            raise AccessError(self.env._("The person who entered a value cannot verify it."))
        todo.sudo().write({'verified': True, 'verified_by': self.env.uid, 'verified_on': fields.Datetime.now()})

    def _nc_require_verified(self):
        """A legal figure nobody checked never reaches a confirmed salary. The answer opens the figures to check."""
        waiting = self.filtered(lambda p: not p.verified)
        if waiting:
            raise RedirectWarning(
                self.env._("These legal figures were not checked against the official text yet: %s. Open them, check "
                           "the values, select them and choose Mark verified.",
                           ', '.join(sorted(set(waiting.mapped('name'))))),
                {'type': 'ir.actions.act_window', 'name': self.env._('Parameters to verify'), 'res_model': self._name,
                 'views': [(False, 'list'), (False, 'form')], 'domain': [('id', 'in', waiting.ids)]},
                self.env._('Review the parameters'))

    @api.model
    def _nc_get(self, country, code, on_date):
        """The value in force on ``on_date`` (latest start date not after it). Raises if none: a missing figure is an
        error, never a silent zero."""
        param = self.sudo().search([('country_code', '=', country), ('code', '=', code),
                                    ('date_from', '<=', on_date)], order='date_from desc', limit=1)
        if not param:
            raise UserError(self.env._("No payroll parameter %(code)s (%(country)s) in force on %(date)s.",
                                       code=code, country=country, date=on_date))
        return param
