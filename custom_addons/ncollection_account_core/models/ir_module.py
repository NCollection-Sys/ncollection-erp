# -*- coding: utf-8 -*-
"""The Accounting app keeps its name when a language is activated later.

``accounting_app_menus.xml`` renames ``account.menu_finance`` (Odoo Community calls it "Invoicing") and writes its
Arabic name on every module load. A language activated AFTER that (Settings > Languages, or a provisioning step) loads
Odoo's own catalogue for it, and the ``account`` catalogue carries ``model:ir.ui.menu,name:account.menu_finance`` =
"الفوترة": the app would turn back into "Invoicing" in that language only. Re-applying the name after every catalogue
load closes that gap; it touches nothing but this one menu name.
"""
from odoo import api, models

APP_NAMES = {
    # xmlid: {language family: name}. English is the record's own source value ("Accounting").
    'account.menu_finance': {'ar': 'المحاسبة'},
}


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _load_module_terms(self, modules, langs, overwrite=False):
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        self.env['ir.ui.menu']._nc_apply_app_names()
        return res


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _nc_apply_app_names(self):
        for xmlid, names in APP_NAMES.items():
            for family, value in names.items():
                self._nc_set_menu_translation(xmlid, family, value)
        return True
