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


# N01: the apps whose tile IS the system itself. They carry no icon of their own, so Odoo fell back to the module's
# packaged icon: the legacy NCollection mark inside a tenant of a white-labelled platform. They show the SYSTEM's app
# icon instead (System Branding: favicon, else logo; synced from the platform to every tenant). A tenant company's
# own logo is never used here: that is the company's identity, not the system's.
SYSTEM_APP_MENUS = ('ncollection_core.menu_ncollection_home_root', 'ncollection_branding.menu_component_playground')


class IrUiMenuSystemIcon(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _nc_system_app_icon_url(self):
        return '/ncollection/brand/app-icon/192?v=%s' % self.env['ncollection.product.branding'].nc_brand()['version']

    @api.model
    def _nc_is_platform_database(self):
        return 'ncollection.tenant' in self.env

    def _nc_tenant_app_icon_url(self):
        """Directive five, R02 (owner decision, supersedes N01 inside a TENANT): the tenant's own logo on the tiles that
        stand for the workspace itself, when the current company has one of its own. None on the platform database
        (it runs the SaaS engine: its tile is the product's) and for a company still on Odoo's default logo."""
        if self._nc_is_platform_database():
            return None
        company = self.env.company.sudo()
        if not company.logo or company.uses_default_logo:
            return None
        return '/web/image/res.company/%d/logo?unique=%s' % (
            company.id, (company.write_date and company.write_date.strftime('%Y%m%d%H%M%S')) or '0')

    @api.model
    def load_web_menus(self, debug):
        menus = super().load_web_menus(debug)
        url = self._nc_tenant_app_icon_url()
        for menu in menus.values():
            if menu.get('xmlid') in SYSTEM_APP_MENUS and menu.get('id') == menu.get('appID'):
                url = url or self._nc_system_app_icon_url()
                menu.update(webIcon=False, webIconData=url, webIconDataMimetype='image/png')
        return menus
