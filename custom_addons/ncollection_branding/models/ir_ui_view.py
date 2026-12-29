# -*- coding: utf-8 -*-
"""Requirement 06: a printed document in TWO languages, from Odoo's own translations.

A report rendered with ``nc_bilingual=<second language>`` in its context reads every QWeb template with each
translatable term written "first / second" (the render language, then the second one). Both texts are the template's
OWN translations (``arch_db`` is ``xml_translate``: one translation per term), so nothing is invented: a term with no
translation, or the same text in both, prints once. User-entered values (descriptions, notes, names) are not template
terms and are never touched. ``nc_bilingual`` is part of the QWeb template cache key (``ir.qweb``), so a bilingual
render never reaches a monolingual one.
"""
from odoo import api, models


BILINGUAL_DOCUMENTS = ('account.report_invoice_document', 'ncollection_account_invoice_layout.report_invoice_modern',
                       'ncollection_uae_einvoicing.report_einvoice_document')


class IrUiView(models.Model):
    _inherit = 'ir.ui.view'

    def _nc_bilingual_root(self):
        """The template a view extends (itself when primary). Only the DOCUMENT body is bilingual: the company
        layouts (header, footer, page numbers) stay in the document's language, so View and Print cannot differ."""
        view = self
        while view.inherit_id and view.mode == 'extension':
            view = view.inherit_id
        return view.key or ''

    @api.depends('arch_db', 'arch_fs', 'arch_updated')
    @api.depends_context('read_arch_from_file', 'lang', 'edit_translations', 'check_translations', 'nc_bilingual')
    def _compute_arch(self):
        super()._compute_arch()
        second = self.env.context.get('nc_bilingual')
        lang = self.env.lang or 'en_US'
        if not second or second == lang or self.env.context.get('edit_translations'):
            return
        if second not in {code for code, _name in self.env['res.lang'].get_installed()}:
            return
        field = self._fields['arch_db']
        for view in self:
            if view.type != 'qweb' or not view.arch_db or view._nc_bilingual_root() not in BILINGUAL_DOCUMENTS:
                continue
            source = view.with_context(lang='en_US', nc_bilingual=False, check_translations=True).arch_db
            first = view.with_context(lang=lang, nc_bilingual=False, check_translations=True).arch_db
            other = view.with_context(lang=second, nc_bilingual=False, check_translations=True).arch_db
            terms = field.get_translation_dictionary(source, {lang: first, second: other})

            def both(term, terms=terms):
                pair = terms.get(term) or {}
                one, two = pair.get(lang) or term, pair.get(second) or term
                return one if one.strip() == two.strip() else '%s / %s' % (one, two)

            view.arch = field.translate(both, source)
