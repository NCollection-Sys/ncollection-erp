# -*- coding: utf-8 -*-
"""The Gantt view type (``nc_gantt``). Community has none; this one is ours, named so that it can never be mistaken
for (or collide with) another product's ``gantt``."""
from odoo import fields, models

GANTT = 'nc_gantt'
_REQUIRED = ('date_start', 'date_stop')
_FIELD_ATTRIBUTES = _REQUIRED + ('default_group_by', 'color', 'progress', 'hours', 'done')


class IrUiView(models.Model):
    _inherit = 'ir.ui.view'

    type = fields.Selection(selection_add=[(GANTT, 'Gantt')])

    def _get_view_info(self):
        return dict(super()._get_view_info(), **{GANTT: {'icon': 'fa fa-tasks'}})

    def _validate_tag_nc_gantt(self, node, name_manager, node_info):
        if not node_info['validate']:
            return
        for attribute in _REQUIRED:
            if not node.get(attribute):
                self._raise_view_error(self.env._("A Gantt view needs the attribute %s.", attribute), node)
        for attribute in _FIELD_ATTRIBUTES:
            name = node.get(attribute)
            if name and name not in name_manager.model._fields:
                self._raise_view_error(self.env._("The Gantt view names an unknown field: %s.", name), node)
