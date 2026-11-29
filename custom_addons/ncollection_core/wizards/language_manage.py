# -*- coding: utf-8 -*-
"""Languages of the workspace, managed by its Workspace Administrator (Settings > General Settings > Languages).

Under Option A the Owner is refused Odoo's own General Settings, which is where "Add Languages" lives; activating a
language writes ``res.lang`` (Odoo: Administration / Settings only). This is the one narrow delegation for it:

  * A language is DATABASE-wide in Odoo (one tenant = one database): every company of the workspace sees it. The
    page says so. Nothing of another tenant is reachable from here.
  * Adding runs Odoo's own installer (``base.language.install``) elevated, ONLY after the Workspace Administrator
    check and the platform's level for the Business Settings section, with ``overwrite=False``: existing and
    customised terms are never replaced, nothing is reinstalled.
  * Removing deactivates (never deletes) a language no user (active or archived) still uses; English stays, and Odoo's
    own res.lang checks (the default language, a website's language) still apply.
  * Every change is audited. Users choose their own language in their Preferences, as in Odoo.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

TENANT_ADMIN = 'ncollection_core.group_tenant_admin'


class NcLanguageManage(models.TransientModel):
    _name = 'ncollection.language.manage'
    _description = 'Workspace Languages'

    active_lang_ids = fields.Many2many('res.lang', 'nc_lang_manage_active_rel', 'wizard_id', 'lang_id',
                                       string='Active Languages', compute='_compute_active_lang_ids')
    add_lang_ids = fields.Many2many('res.lang', 'nc_lang_manage_add_rel', 'wizard_id', 'lang_id',
                                    string='Languages to Add', context={'active_test': False},
                                    domain=[('active', '=', False)])
    remove_lang_ids = fields.Many2many('res.lang', 'nc_lang_manage_remove_rel', 'wizard_id', 'lang_id',
                                       string='Languages to Remove', domain=[('active', '=', True),
                                                                             ('code', '!=', 'en_US')])

    def _compute_active_lang_ids(self):
        langs = self.env['res.lang'].search([('active', '=', True)])
        for wizard in self:
            wizard.active_lang_ids = langs

    @api.model
    def _nc_require_admin(self):
        if self.env.su:
            return
        if not self.env.user.has_group(TENANT_ADMIN):
            raise AccessError(self.env._("Only a workspace administrator can manage the workspace languages."))
        self.env['ncollection.settings.policy']._nc_require('business', 'edit')

    @api.model
    def default_get(self, fields_list):
        self._nc_require_admin()
        return super().default_get(fields_list)

    def action_apply(self):
        self.ensure_one()
        self._nc_require_admin()
        added = self.add_lang_ids.filtered(lambda lang: not lang.active)
        removed = self.remove_lang_ids.filtered(lambda lang: lang.active and lang.code != 'en_US')
        if added & removed:
            raise UserError(self.env._("A language cannot be added and removed at the same time."))
        for lang in removed:
            users = self.env['res.users'].sudo().with_context(active_test=False).search_count(
                [('lang', '=', lang.code)])
            if users:
                raise UserError(self.env._(
                    "%(lang)s is still the language of %(count)s user(s). Change their language first.",
                    lang=lang.name, count=users))
        if added:
            # Odoo's own installer: activates the language and loads the installed modules' terms, never overwriting
            self.env['base.language.install'].sudo().create({
                'lang_ids': [(6, 0, added.ids)], 'overwrite': False}).lang_install()
        if removed:
            removed.sudo().write({'active': False})   # res.lang.write keeps Odoo's own checks (default language)
        if added or removed:
            self.env.user._nc_audit('admin_settings_change', 'workspace languages: added %s, removed %s' % (
                ', '.join(added.mapped('code')) or '-', ', '.join(removed.mapped('code')) or '-'))
        return {'type': 'ir.actions.client', 'tag': 'reload'}


class NcBusinessSettings(models.TransientModel):
    _inherit = 'ncollection.business.settings'

    nc_languages = fields.Char(string='Active Languages', compute='_compute_nc_languages')

    def _compute_nc_languages(self):
        names = ', '.join(self.env['res.lang'].search([('active', '=', True)]).mapped('name'))
        for page in self:
            page.nc_languages = names
