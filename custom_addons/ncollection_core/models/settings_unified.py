# -*- coding: utf-8 -*-
"""REQ-005: ONE General Settings page.

Before, the Settings app had two competing top entries: "All App Settings" (Odoo's own ``res.config.settings`` form:
every installed application, the guarded save of models/module_settings.py) and "General Settings" (the curated
``ncollection.business.settings`` page: Users & Access, the six Company functions, Workspace links and a subset of
application settings). The Settings app itself already opened the right one for the user
(``ncollection.business.settings.nc_settings_entry_action``).

Now "General Settings" is that same entry, and "All App Settings" is no longer a menu (its action stays, so old links
keep working). The full form gets the curated page's link blocks (Users & Access, Company: Edit Company, Document
Layout, Appearance, Print Settings, Document Stamps, Interface Text; Workspace) inside its own General Settings app,
each shown by the same per-section level as on the curated page; every target page checks again. Values and saving
are unchanged: the full form keeps Odoo's ``execute`` behind the existing guard, the curated page keeps its own.
"""
from odoo import fields, models

from .settings_policy import SECTION_KEYS


class ResConfigSettingsUnified(models.TransientModel):
    _inherit = 'res.config.settings'

    for _key in SECTION_KEYS:
        locals()['nc_level_%s' % _key] = fields.Char(compute='_compute_nc_unified_levels')
    del _key
    nc_can_delegate = fields.Boolean(compute='_compute_nc_unified_levels')

    def _compute_nc_unified_levels(self):
        page = self.env['ncollection.business.settings'].new({})
        page._compute_nc_levels()
        for settings in self:
            for key in SECTION_KEYS:
                settings['nc_level_%s' % key] = page['nc_level_%s' % key]
            settings.nc_can_delegate = page.nc_can_delegate
