# -*- coding: utf-8 -*-
"""Dated payroll parameters (rates, thresholds, bands) - the ONLY place a localization number lives.

Rules never hard-code a legal figure: they read ``payroll.param('EG_SI_MAX')`` for the payslip's period. Every value
carries its legal source and a VERIFIED flag. A batch whose payslips used an unverified value cannot be approved
(``hr.payslip.run.action_nc_approve``): a figure taken from a secondary source never reaches a posted salary entry
until a payroll manager has checked it against the official text. Nothing here claims legal compliance.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError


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

    _code_date_unique = models.Constraint('unique(country_code, code, date_from)',
                                          'One value per parameter and start date.')

    def write(self, vals):
        if {'value', 'date_from', 'code', 'country_code'} & set(vals):
            vals = dict(vals, verified=False, verified_by=False, verified_on=False)   # a changed value is re-checked
        return super().write(vals)

    def action_verify(self):
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager can verify a payroll parameter."))
        missing = self.filtered(lambda p: not (p.source or '').strip())
        if missing:
            raise UserError(self.env._("Record the legal source first: %s", ', '.join(missing.mapped('code'))))
        self.sudo().write({'verified': True, 'verified_by': self.env.uid, 'verified_on': fields.Datetime.now()})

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
