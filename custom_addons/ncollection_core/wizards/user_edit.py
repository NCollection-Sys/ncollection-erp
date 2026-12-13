# -*- coding: utf-8 -*-
"""Directive five, R03: the "Edit user" dialog of the workspace user form - details, roles and permission profiles in
one screen. The tenant Owner holds no base.group_erp_manager (Option A), so Odoo's own user form stays read-only for
them; this dialog writes ONLY through the guarded public methods ``nc_update_profile`` and ``nc_set_roles``
(administrator + Settings policy + protected accounts + no self-elevation + last-administrator guard + audit)."""
from odoo import api, fields, models


class UserEdit(models.TransientModel):
    _name = 'ncollection.user.edit'
    _description = 'Edit a workspace user'

    user_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='cascade',
                              domain=[('share', '=', False)])
    name = fields.Char(string='Full name', required=True)
    login = fields.Char(string='Username', required=True)
    email = fields.Char(string='Contact email')
    phone = fields.Char()
    lang = fields.Selection(selection='_lang_selection', string='Language')
    role_ids = fields.Many2many('ncollection.role', 'ncollection_user_edit_role_rel', 'wizard_id', 'role_id',
                                string='Roles', domain=[('nc_single_profile_id', '=', False)])
    profile_ids = fields.Many2many('ncollection.permission.profile', 'ncollection_user_edit_profile_rel',
                                   'wizard_id', 'profile_id', string='Permission profiles')

    @api.model
    def _lang_selection(self):
        return self.env['res.lang'].get_installed()

    @api.model
    def _nc_defaults_for(self, user):
        current = user.sudo()._nc_current_roles()
        return {'user_id': user.id, 'name': user.name, 'login': user.login, 'email': user.email or False,
                'phone': user.phone or False, 'lang': user.lang,
                'role_ids': [(6, 0, current.filtered(lambda r: not r.nc_single_profile_id).ids)],
                'profile_ids': [(6, 0, current.nc_single_profile_id.ids)]}

    def action_apply(self):
        self.ensure_one()
        user = self.user_id
        user.nc_update_profile(name=self.name, email=self.email or '', login=self.login, phone=self.phone or '',
                               lang=self.lang or None)
        wanted = self.role_ids.filtered(lambda r: not r.nc_single_profile_id) | user._nc_profile_roles(
            self.profile_ids)
        if set(wanted.ids) != set(user.sudo()._nc_current_roles().ids):
            user.nc_set_roles(wanted.ids)
        return {'type': 'ir.actions.act_window_close'}
