# -*- coding: utf-8 -*-
"""Import: a Country cell resolves in ANY interface language (see country_resolver), and is never guessed.

Odoo's importer resolves a many2one by ``name_search(value, '=')`` in the IMPORTING user's language, so with Arabic
as the interface an English name ("Egypt"), an ISO code or "UAE" found nothing, and with several matches it silently
took the first. For ``res.country`` (only) the value is resolved here first: one country -> that country; several ->
the row is refused naming the value; none -> Odoo's own path runs and refuses the row with its "No matching record"
message (row and value included). Every other relational field is untouched.
"""
from odoo import models

from .country_resolver import country_index, resolve_country


class IrFieldsConverter(models.AbstractModel):
    _inherit = 'ir.fields.converter'

    def _nc_country_index(self):
        """The country index, built once per transaction and per state of the countries (a large import resolves
        thousands of rows against one index; a country added meanwhile rebuilds it)."""
        self.env["res.country"].flush_model(["write_date"])
        self.env.cr.execute("SELECT count(*), max(write_date) FROM res_country")
        key = ('nc_country_index', self.env.cr.fetchone(),
               tuple(sorted(code for code, _name in self.env["res.lang"].get_installed())))
        cache = self.env.cr.cache
        if key not in cache:
            cache[key] = country_index(self.env)
        return cache[key]

    def db_id_for(self, model, field, subfield, value, savepoint):
        if field.comodel_name == 'res.country' and subfield is None and isinstance(value, str) and value.strip():
            index = self._nc_country_index()
            found = resolve_country(self.env, value, index)
            if len(found) == 1:
                return next(iter(found)), []
            if len(found) > 1:
                names = ', '.join(sorted(self.env['res.country'].browse(found).mapped('name')))
                raise self._format_import_error(
                    ValueError,
                    self.env._("The country '%(value)s' in field '%%(field)s' is ambiguous (it could be: "
                               "%(names)s). Use the ISO code or the full country name."),
                    {'value': value, 'names': names},
                )
        return super().db_id_for(model, field, subfield, value, savepoint)
