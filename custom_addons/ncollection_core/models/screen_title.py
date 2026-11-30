# -*- coding: utf-8 -*-
"""No breadcrumb or page title shows a technical identifier (Requirement 06 - a standing rule, see
docs/markdown/SCREEN_TITLES_AND_BREADCRUMBS.md).

A window action that opens a form on a record puts that record's ``display_name`` in the breadcrumb and the page title.
For a model with no name of its own (no ``_rec_name``), Odoo's default ``display_name`` is ``"<model>,<id>"``: measured
on the real platform as ``ncollection.fin.appearance,1`` (Settings > Financial Appearance), ``ncollection.subscription.
dashboard,NewId_0x...`` for a fresh record, and Inventory's "Adjust Valuation" (``product.value``) and "My Dashboard"
(``board.board``). The fix belongs to the data source, once for every model: such a record - new OR saved - is titled
by its model's description (``ir.model``, in the user's language) instead of the technical string. Every model that has
a name keeps Odoo's own ``display_name``, and a model with its own title (the SaaS Summary) overrides this as before.
Only Odoo's exact fallback string is replaced, so nothing a model computes itself is ever touched.
"""
from odoo import models
from odoo.orm.identifiers import NewId


class Base(models.AbstractModel):
    _inherit = 'base'

    def _compute_display_name(self):
        super()._compute_display_name()
        if self._rec_name:
            return
        title = None
        for record in self:
            fresh = isinstance(record.id, NewId) and not record.id.origin
            if fresh or record.display_name == '%s,%s' % (record._name, record.id):
                if title is None:
                    title = self.env['ir.model']._get(self._name).name or self._description or self._name
                record.display_name = title
