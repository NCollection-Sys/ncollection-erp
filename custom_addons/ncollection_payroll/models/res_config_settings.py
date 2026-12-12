# -*- coding: utf-8 -*-
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # OCA payroll (19.0 @29747b3) declares this setting default=True, but the payslip reads the bare system parameter
    # (absent = recompute). The page showed "do not recompute" while payslips recomputed, and unticking it could never
    # be saved (an unset Boolean parameter reloads as the default). The default now says what the engine does.
    prevent_compute_on_confirm = fields.Boolean(default=False)
