# -*- coding: utf-8 -*-
"""R14: Export is a permission, enforced on the server too (Standing Rule 4).

Odoo 19 shows the Export action only to ``base.group_allow_export`` (list_controller.js ``isExportEnable``) but its
``/web/export/csv`` and ``/web/export/xlsx`` routes do not check that group, so a user without it could still post
an export request. These overrides add the same check before Odoo's own code runs; everything else (which records,
which fields, access rules) stays Odoo's.
"""
from odoo import http
from odoo.exceptions import AccessError
from odoo.http import request

from odoo.addons.web.controllers.export import CSVExport, ExcelExport


def _require_export_right():
    if not request.env.user.has_group('base.group_allow_export'):
        raise AccessError(request.env._("You are not allowed to export data."))


class NcCSVExport(CSVExport):

    @http.route()
    def web_export_csv(self, data):
        _require_export_right()
        return super().web_export_csv(data)


class NcExcelExport(ExcelExport):

    @http.route()
    def web_export_xlsx(self, data):
        _require_export_right()
        return super().web_export_xlsx(data)
