# -*- coding: utf-8 -*-
"""R14: Export is a permission at the ORM too (Standing Rule 4).

``controllers/export_guard.py`` guards Odoo's /web/export routes; ``export_data`` is also callable directly over
JSON-RPC (/json/2, call_kw), so the same right is required here. A superuser environment (server code) passes.
"""
from odoo import models
from odoo.exceptions import AccessError


class BaseExportPermission(models.AbstractModel):
    _inherit = 'base'

    def export_data(self, fields_to_export):
        if not self.env.su and not self.env.user.has_group('base.group_allow_export'):
            raise AccessError(self.env._("You are not allowed to export data."))
        return super().export_data(fields_to_export)
