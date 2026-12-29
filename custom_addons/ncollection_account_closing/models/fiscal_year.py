# -*- coding: utf-8 -*-
"""Fiscal years that are not twelve months long (the first year of a company, a change of year end). A year entered
here answers Odoo's own ``compute_fiscalyear_dates``, so every report and opening balance follows it; otherwise
the company's last day / last month keep deciding."""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class NcFiscalYear(models.Model):
    _name = 'ncollection.fiscal.year'
    _description = 'Fiscal Year'
    _order = 'date_from desc'
    _check_company_auto = True

    name = fields.Char(required=True)
    date_from = fields.Date(string='Start Date', required=True)
    date_to = fields.Date(string='End Date', required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company.root_id)

    @api.constrains('date_from', 'date_to', 'company_id')
    def _check_dates(self):
        for year in self:
            if year.date_to < year.date_from:
                raise ValidationError(self.env._("A fiscal year cannot end before it starts."))
            if self.search_count([
                    ('id', '!=', year.id), ('company_id', '=', year.company_id.id),
                    ('date_from', '<=', year.date_to), ('date_to', '>=', year.date_from)], limit=1):
                raise ValidationError(self.env._("“%s” overlaps another fiscal year of the same company.", year.name))


class ResCompany(models.Model):
    _inherit = 'res.company'

    def compute_fiscalyear_dates(self, current_date):
        dates = super().compute_fiscalyear_dates(current_date)
        years = self.env['ncollection.fiscal.year'].sudo().search([('company_id', '=', self.root_id.id)])
        if not years:
            return dates
        day = fields.Date.to_date(current_date)
        exact = years.filtered(lambda y: y.date_from <= day <= y.date_to)
        if exact:
            return dict(dates, date_from=exact.date_from, date_to=exact.date_to)
        # The ordinary year gives way to the entered ones on both sides.
        before = [y.date_to for y in years if dates['date_from'] <= y.date_to < day]
        after = [y.date_from for y in years if day < y.date_from <= dates['date_to']]
        if before:
            dates['date_from'] = max(before) + timedelta(days=1)
        if after:
            dates['date_to'] = min(after) - timedelta(days=1)
        return dates
