# -*- coding: utf-8 -*-
"""Directive four, req 1: the "Change roles" dialog of the workspace user form.

The tenant Owner is least-privileged (Option A: no ``base.group_erp_manager``), so Odoo's ACL keeps the user form
read-only for them and the Roles tags could not be edited there. This dialog is the screen over the ONE public,
guarded entry point ``res.users.nc_set_roles`` (administrator + Settings policy + no administration through a custom
role + last-administrator guard + provenance + audit). Several roles (= permission profiles) per user; removing one
keeps every right another still gives. Nothing is written here that ``nc_set_roles`` does not check.
"""
from odoo import fields, models


class UserRoles(models.TransientModel):
    _name = 'ncollection.user.roles'
    _description = 'Change the roles of a workspace user'

    user_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='cascade',
                              domain=[('share', '=', False)])
    role_ids = fields.Many2many('ncollection.role', string='Roles',
                                domain=[('nc_single_profile_id', '=', False)])  # unavailable: refused by nc_set_roles
    # directive five, req 01: several module permission profiles given straight to the user, same engine
    profile_ids = fields.Many2many('ncollection.permission.profile', string='Permission profiles')

    def action_apply(self):
        self.ensure_one()
        profile_roles = self.user_id._nc_profile_roles(self.profile_ids)
        self.user_id.nc_set_roles((self.role_ids.filtered(lambda r: not r.nc_single_profile_id) | profile_roles).ids)
        return {'type': 'ir.actions.act_window_close'}
