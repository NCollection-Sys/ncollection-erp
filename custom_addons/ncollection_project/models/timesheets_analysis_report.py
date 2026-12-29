from odoo import api, fields, models


class TimesheetsAnalysisReport(models.Model):
    """The analysis shares the timesheet search view, so what that view filters on must exist here too."""

    _inherit = 'timesheets.analysis.report'

    nc_validated = fields.Boolean(string='Validated', readonly=True)

    @api.model
    def _select(self):
        return super()._select() + """,
                A.nc_validated AS nc_validated
        """
