# -*- coding: utf-8 -*-
from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _nc_set_menu_translation(self, xmlid, lang, value):
        """Write one menu's translated name in ``lang`` AND every installed regional variant of the same language.

        For data files that must CHANGE a name a database already holds in another language: loading a catalogue never
        overwrites an existing translation, so the catalogue alone cannot rename a card on a database that was
        installed before. ``update_field_translations`` raises for a language that is not activated, which would fail
        the install of a fresh database (and the CI test database) that never loaded it, hence the guard. Idempotent.

        Variants: a workspace may read Arabic as ``ar_001`` OR as a regional code (Odoo 19 ships ``ar_SY``). Writing
        only ``ar_001`` left a Syrian-Arabic workspace on Odoo's own catalogue word for the same menu (the Accounting
        app read "الفوترة" there). The family is the part before the underscore. Lives in ncollection_branding because
        both layers (platform and tenant) depend on it."""
        family = lang.split('_')[0]
        langs = [code for code, _name in self.env['res.lang'].get_installed()
                 if code == lang or code.split('_')[0] == family]
        menu = self.env.ref(xmlid, raise_if_not_found=False)
        if not langs or not menu:
            return False
        menu.update_field_translations('name', {code: value for code in langs})
        return True
