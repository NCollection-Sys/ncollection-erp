# -*- coding: utf-8 -*-
"""Margins per project, for all projects at once. The figures are the ones of Odoo's own project dashboard
(``_get_profitability_items``): computed there, listed here, so the two can never disagree."""
from odoo import api, fields, models


class ProjectProject(models.Model):
    _inherit = 'project.project'

    nc_currency_id = fields.Many2one('res.currency', compute='_compute_nc_margins', string='Company Currency')
    nc_revenue = fields.Monetary('Invoiced', compute='_compute_nc_margins', currency_field='nc_currency_id')
    nc_cost = fields.Monetary('Costs', compute='_compute_nc_margins', currency_field='nc_currency_id')
    nc_margin = fields.Monetary('Margin', compute='_compute_nc_margins', currency_field='nc_currency_id')
    nc_margin_rate = fields.Float('Margin %', compute='_compute_nc_margins')
    nc_forecast_revenue = fields.Monetary('Expected Revenue', compute='_compute_nc_margins',
                                          currency_field='nc_currency_id',
                                          help="Invoiced, and still to invoice on the project's sales orders.")
    nc_forecast_cost = fields.Monetary('Expected Costs', compute='_compute_nc_margins',
                                       currency_field='nc_currency_id',
                                       help="Costs so far, and still to be billed on the project's purchase orders.")
    nc_forecast_margin = fields.Monetary('Expected Margin', compute='_compute_nc_margins',
                                         currency_field='nc_currency_id')
    nc_forecast_margin_rate = fields.Float('Expected Margin %', compute='_compute_nc_margins')

    @api.depends_context('uid')
    def _compute_nc_margins(self):
        allowed = self.env.user.has_group('project.group_project_manager')
        for project in self:
            company = project.company_id or self.env.company
            revenue = cost = to_invoice = to_bill = 0.0
            if allowed and project._origin.id:
                items = project._origin._get_profitability_items(False)
                revenue = items['revenues']['total']['invoiced']
                to_invoice = items['revenues']['total']['to_invoice']
                cost = items['costs']['total']['billed']             # costs are negative figures
                to_bill = items['costs']['total']['to_bill']
            project.nc_currency_id = company.currency_id
            project.nc_revenue, project.nc_cost = revenue, cost
            project.nc_margin = revenue + cost
            project.nc_margin_rate = (revenue + cost) / revenue if revenue else 0.0
            expected = revenue + to_invoice
            project.nc_forecast_revenue, project.nc_forecast_cost = expected, cost + to_bill
            project.nc_forecast_margin = expected + cost + to_bill
            project.nc_forecast_margin_rate = project.nc_forecast_margin / expected if expected else 0.0
