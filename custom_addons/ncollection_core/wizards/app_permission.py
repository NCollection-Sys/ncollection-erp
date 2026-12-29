# -*- coding: utf-8 -*-
"""Settings > Users & Access > Application Permissions: who holds which level of which application, on one screen
(docs/markdown/APPLICATION_PERMISSIONS.md; owner decision 2026-12-29: every Owner holds the top
level of every application; this screen is for everybody else).

Nothing is kept here and nothing is granted here: the rows are read from the groups people hold each time the screen
opens, and choosing a level calls ``res.users.nc_set_profiles`` (administrator only, Settings policy, forbidden
groups, provenance, audit), the same engine as Change roles.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class AppPermission(models.TransientModel):
    _name = 'ncollection.app.permission'
    _description = 'Application permission of a user'
    _order = 'is_owner desc, user_id, application, id'

    user_id = fields.Many2one('res.users', string='Person', required=True, readonly=True, ondelete='cascade')
    # Odoo's own division: one privilege = one application with its levels (Sales and Point of Sale share a category)
    privilege_id = fields.Many2one('res.groups.privilege', required=True, readonly=True, ondelete='cascade')
    level_ids = fields.Many2many('ncollection.permission.profile', string='Levels', readonly=True)
    application = fields.Char(readonly=True)
    is_owner = fields.Boolean(string='Owner', readonly=True)
    level = fields.Char(string='Level now', readonly=True)
    source = fields.Char(string='Comes from', readonly=True)
    has_level = fields.Boolean(readonly=True)
    profile_id = fields.Many2one(
        'ncollection.permission.profile', string='Give level', ondelete='cascade',
        domain="[('id', 'in', level_ids)]",
        help="Given on top of what the person's roles already bring. Clear it to take back what was given here.")

    # ------------------------------------------------------------------ reading
    @api.model
    def _nc_levels(self):
        """{application: its discovered levels}, the applications installed in this workspace."""
        levels = {}
        for profile in self.env['ncollection.permission.profile'].sudo().search([('discovered', '=', True)]):
            if profile.source_group_id.privilege_id:
                privilege = profile.source_group_id.privilege_id
                levels[privilege] = levels.get(privilege, profile.browse()) | profile
        return levels

    @api.model
    def _nc_user_state(self, user):
        user = user.sudo()
        current = user._nc_current_roles()
        roles = current.filtered(lambda role: not role.nc_single_profile_id)
        return {
            'held': user.all_group_ids, 'base': user._nc_base_groups(), 'given': current.nc_single_profile_id,
            'roles': [(role.name, role.group_ids | role.group_ids.all_implied_ids) for role in roles]}

    def _nc_row_vals(self, levels, state):
        held = levels.filtered(lambda level: level.source_group_id in state['held'])
        top = held.filtered(lambda level: not any(
            level.source_group_id in other.source_group_id.all_implied_ids for other in held - level))
        given = state['given'] & levels
        given_groups = given.group_ids | given.group_ids.all_implied_ids
        other_groups = (state['given'] - levels).group_ids
        other_groups |= other_groups.all_implied_ids
        sources = []
        for level in top:
            names = [name for name, groups in state['roles'] if level.source_group_id in groups]
            if names:
                sources += [self.env._("Role: %s", name) for name in names]
            elif level.source_group_id in given_groups:
                sources.append(self.env._("Given here"))
            elif level.source_group_id in other_groups:
                sources.append(self.env._("Another permission given"))
            else:
                sources.append(self.env._("Held directly"))
        return {'level': ', '.join(top.source_group_id.mapped('name')) or False, 'has_level': bool(top),
                'source': ', '.join(dict.fromkeys(sources)) or False, 'profile_id': given[:1].id}

    @api.model
    def action_nc_open(self):
        """The screen, rebuilt from what is really held now."""
        self.env['ncollection.role']._nc_require_administrator()
        owner = self.env.ref('ncollection_core.group_role_owner')
        levels = self._nc_levels()
        users = self.env['res.users'].sudo().search([('share', '=', False), ('nc_platform_proxy', '=', False)])
        rows = []
        for user in users:
            if user.login == '__system__' or user.login.endswith('@ncollection.internal'):
                continue
            state = self._nc_user_state(user)
            for privilege, app_levels in levels.items():
                rows.append(dict(self._nc_row_vals(app_levels, state), user_id=user.id,
                                 privilege_id=privilege.id, application=privilege.name,
                                 level_ids=[(6, 0, app_levels.ids)],
                                 is_owner=owner in state['held']))
        lines = self.with_context(nc_app_permission_build=True).create(rows)
        action = self.env['ir.actions.act_window']._for_xml_id('ncollection_core.action_app_permission')
        action['domain'] = [('id', 'in', lines.ids)]
        return action

    # ------------------------------------------------------------------ giving a level
    def write(self, vals):
        if self.env.context.get('nc_app_permission_build'):
            return super().write(vals)
        if set(vals) - {'profile_id'}:
            raise UserError(self.env._("Only the level can be changed here."))
        self.env['ncollection.role']._nc_require_administrator()
        profile = self.env['ncollection.permission.profile'].browse(vals.get('profile_id') or []).exists()
        for row in self:
            row._nc_give(profile)
        return True

    def _nc_give(self, profile):
        self.ensure_one()
        user = self.user_id
        all_levels = self._nc_levels()
        levels = all_levels.get(self.privilege_id.sudo(), self.env['ncollection.permission.profile'].sudo())
        state = self._nc_user_state(user)
        others, mine = state['given'] - levels, state['given'] & levels
        if profile:
            if profile not in levels:
                raise ValidationError(self.env._("%(level)s is not a level of %(app)s.",
                                                 level=profile.name, app=self.application))
            if profile != mine:
                kept = state['base'] | others.group_ids | others.group_ids.all_implied_ids
                if profile.sudo().group_ids <= kept:
                    raise UserError(self.env._(
                        "%(person)s already has %(level)s or more in %(app)s through a role or directly, so giving "
                        "it changes nothing. To lower the level, change the person's roles.",
                        person=user.name, level=profile.name, app=self.application))
        user.nc_set_profiles((others | profile).ids)
        # one application can bring a level of another one (Point of Sale brings Inventory): refresh the person's rows
        state = self._nc_user_state(user)
        for row in self.search([('user_id', '=', user.id), ('create_uid', '=', self.env.uid)]) | self:
            row.with_context(nc_app_permission_build=True).write(self._nc_row_vals(
                all_levels.get(row.privilege_id.sudo(), levels.browse()), state))
