# -*- coding: utf-8 -*-
"""R14: which user holds which CUSTOM role, and which groups that assignment itself added (provenance).

Why it is stored (security review of R14, finding 1 / 2): a role's holders used to be INFERRED from the groups ("every
user whose groups contain the role's groups"), so editing a role touched people who never received it - the platform
administrator, other Owners - and removing a group from the role stripped it from them even when they held it
directly. With assignments:
  * a change to a custom role (or to one of its profiles) is re-applied ONLY to users the role was given to;
  * a group is taken away only if THIS assignment added it, and no other assignment of the same user still brings it;
    a group the user already had (given by hand, by a standard role, runtime-linked) is never removed by a role change;
  * assignments that existed before this version are imported with ``provenance_known = False``: nothing is ever
    removed from those users automatically (additions still reach them); an administrator re-assigns to make it exact.
Standard roles keep their existing behaviour (their groups are data and never change at runtime).
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class RoleAssignment(models.Model):
    _name = 'ncollection.role.assignment'
    _description = 'Custom role held by a user'
    _order = 'user_id, role_id'

    user_id = fields.Many2one('res.users', required=True, ondelete='cascade', index=True, readonly=True)
    role_id = fields.Many2one('ncollection.role', required=True, ondelete='cascade', index=True, readonly=True)
    granted_group_ids = fields.Many2many(
        'res.groups', 'ncollection_role_assignment_group_rel', 'assignment_id', 'group_id', readonly=True,
        string='Groups added by this role', help="Only these groups are ever taken away when the role changes.")
    provenance_known = fields.Boolean(
        default=True, readonly=True,
        help="False for assignments found when this version was installed: their groups are never removed "
             "automatically.")

    _user_role_unique = models.Constraint('unique(user_id, role_id)', 'A user holds a role only once.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise ValidationError(self.env._("Role assignments are made through the user's roles."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise ValidationError(self.env._("Role assignments are made through the user's roles."))
        return super().write(vals)

    @api.model
    def _nc_import_legacy(self):
        """Once, at upgrade: record the users who hold a custom role today. Administrators (tenant_admin / system) are
        never imported - holding a superset of a role's groups is not having been given it."""
        admin = self.env.ref('ncollection_core.group_tenant_admin')
        users = self.env['ncollection.role']._nc_workspace_users().filtered(lambda u: admin not in u.all_group_ids)
        existing = {(a.user_id.id, a.role_id.id) for a in self.sudo().search([])}
        vals = []
        for role in self.env['ncollection.role'].sudo().search([('kind', '=', 'custom')]):
            groups = role.group_ids
            if not groups:
                continue
            for user in users:
                if groups <= user.all_group_ids and (user.id, role.id) not in existing:
                    vals.append({'user_id': user.id, 'role_id': role.id, 'provenance_known': False})
        self.sudo().create(vals)
        return len(vals)
