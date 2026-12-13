# -*- coding: utf-8 -*-
"""Directive five, R05: the Email Marketing dashboard's inbox filters, remembered per user (Odoo's own per-user
settings record: one row per user)."""
from odoo import fields, models


class ResUsersSettings(models.Model):
    _inherit = 'res.users.settings'

    nc_inbox_filters = fields.Json('Dashboard inbox filters')
