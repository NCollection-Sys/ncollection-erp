# -*- coding: utf-8 -*-
"""N06: the tenant Owner can import (Customers, Suppliers, Contacts...) again.

Odoo core's import screen (``base_import.import.get_fields_tree``) lists Properties and reads the ``display_name`` of
``properties.base.definition``, whose compute reads ``properties_field_id`` - an ``ir.model.fields`` record. Stock Odoo
lets only ``base.group_erp_manager`` read ``ir.model.fields``; the tenant Owner no longer holds it (Option A, least
privilege), so every import as the Owner died with "You are not allowed to access 'Fields'".

Only that label is computed with sudo here: "<model description> Properties", schema metadata the user's own import
screen shows anyway. No access right is granted, no group changes, no record of the definition is exposed beyond its
name, and the core text (and its translation) stays core's own."""
from odoo import api, models


class PropertiesBaseDefinition(models.Model):
    _inherit = 'properties.base.definition'

    @api.depends('properties_field_id')
    def _compute_display_name(self):
        privileged = self.sudo()
        super(PropertiesBaseDefinition, privileged)._compute_display_name()
        for definition, computed in zip(self, privileged):
            definition.display_name = computed.display_name
