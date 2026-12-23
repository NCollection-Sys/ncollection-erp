# -*- coding: utf-8 -*-
"""REQ-006 A10 / B3: a quotation / sales order / RFQ / purchase order takes part in Form Layout & Field Management
(``ncollection.form.layout``, ncollection_account_invoice_layout) and in its default editable lines.

The layout engine belongs to the Accounting companion, which a Sales-only workspace does not have: it is looked up in
the registry, never imported. Without it every hook below is a no-op and the form is Odoo's own.
"""
from odoo import Command, api, models

LAYOUT_MODEL = 'ncollection.form.layout'


class NcOrderFormMixin(models.AbstractModel):
    _name = 'nc.order.form.mixin'
    _description = 'Order form: layout, defaults and default lines'

    # ------------------------------------------------------------------ Form Layout & Field Management
    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        if LAYOUT_MODEL in self.env:
            return self.env[LAYOUT_MODEL]._nc_view_cache_key(self, key, view_type, options)
        return key

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form' and LAYOUT_MODEL in self.env:
            arch = self.env[LAYOUT_MODEL]._nc_apply_to_view(self, arch, options)
        return arch, view

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if LAYOUT_MODEL in self.env:
            return self.env[LAYOUT_MODEL]._nc_document_defaults(self, values, fields_list)
        return values

    @api.model
    def _add_missing_default_values(self, values):
        # an API create, an import or a document another application generates never receives form defaults
        return super(NcOrderFormMixin, self.with_context(nc_skip_layout_defaults=True))._add_missing_default_values(
            values)

    # ------------------------------------------------------------------ default lines nobody typed into
    @api.model
    def _nc_drop_placeholders(self, vals):
        commands = vals.get('order_line')
        if not isinstance(commands, (list, tuple)):
            return vals
        kept = []
        for command in commands:
            if isinstance(command, (list, tuple)) and len(command) == 3 and command[0] == Command.CREATE \
                    and isinstance(command[2], dict):
                line = dict(command[2])
                if line.pop('nc_placeholder', False) and not line.get('product_id'):
                    continue                              # untouched default line: never stored
                command = (command[0], command[1], line)
            kept.append(command)
        return dict(vals, order_line=kept)

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._nc_drop_placeholders(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._nc_drop_placeholders(vals))
