# -*- coding: utf-8 -*-
"""Workspace roles: named bundles of REAL Odoo groups.

There is no permission engine of our own here. A role is only a convenient, translated name for a set of
``res.groups``; what a user may do is, and stays, decided by those groups, their ACL rows (``ir.model.access``) and
the record rules. Holding a role means holding all of its groups, so the role list, the access matrix and the user
form can never disagree with what Odoo enforces: the "role" is derived from the groups, not stored next to them.

  * STANDARD roles (data) name groups by external id. The ids are resolved when they are needed, so a role whose
    application is not installed in this workspace (no Inventory, no HR...) reports itself as unavailable instead of
    pointing at a group that does not exist, and a workspace picks it up on its own when the application is installed.
  * CUSTOM roles are made by a workspace administrator from the groups of the installed applications. A custom role
    can never carry a group that would hand over administration of the workspace, of the platform or of the service
    accounts (``FORBIDDEN_GROUPS`` and everything that implies them): that is checked on every create / write,
    whichever way the call arrives.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

# Groups a custom role may never contain, nor any group that implies one of them (checked on the transitive closure).
FORBIDDEN_GROUPS = (
    'base.group_system',                        # the whole workspace
    'base.group_erp_manager',                   # access rights: could grant itself anything
    'base.group_portal', 'base.group_public',   # not employees
    'ncollection_core.group_config_sync',       # platform service accounts
    'ncollection_core.group_cron_service',
    'ncollection_core.group_role_owner',        # the standard Administrator role, never re-created by hand
    'ncollection_branding.group_system_branding_manager',   # the SYSTEM's identity: platform staff only
    'ncollection_core.group_tenant_admin',      # workspace administration, granted only by the Owner role
    'ncollection_subscription.group_platform_admin',   # platform staff (only where platform modules are installed)
    'ncollection_reseller.group_reseller',
    'ncollection_uae_einvoicing.group_einvoice_service',   # service account: decrypts provider credentials
)
# Workspace administration is group_tenant_admin (Option A). base.group_system implies it, so the platform
# administrator and the superuser still satisfy every check written against it.
ADMIN_GROUP = 'ncollection_core.group_tenant_admin'
_STANDARD_EDITABLE = {'active', 'sequence', 'description', 'name'}


class NcollectionRole(models.Model):
    _name = 'ncollection.role'
    _description = 'Workspace role'
    _order = 'sequence, name, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, index=True, copy=False, readonly=True,
                       help="Stable identifier of the role. Standard roles keep theirs across upgrades.")
    description = fields.Text(translate=True)
    kind = fields.Selection([('standard', 'Standard'), ('custom', 'Custom')], required=True, default='custom',
                            readonly=True)
    sequence = fields.Integer(default=50)
    active = fields.Boolean(default=True)
    group_xmlids = fields.Char(
        readonly=True, copy=False,
        help="Standard roles: the external ids of the access groups this role stands for, comma separated.")
    custom_group_ids = fields.Many2many(
        'res.groups', 'ncollection_role_group_rel', 'role_id', 'group_id', string='Groups',
        help="Custom roles: the access groups this role grants.")
    profile_ids = fields.Many2many(
        'ncollection.permission.profile', 'ncollection_role_profile_rel', 'role_id', 'profile_id',
        string='Application access',
        help="Custom roles: the application access levels this role is made of (R14). Their groups are granted.")

    # Directive five, req 01 - a profile given STRAIGHT to a user is carried by this hidden one-profile role, so
    # direct profiles use the very same assignment / provenance / resync engine as roles (one engine, no second store).
    nc_single_profile_id = fields.Many2one(
        'ncollection.permission.profile', readonly=True, copy=False, index=True, ondelete='cascade',
        string='Carries the profile', help='Set on the hidden role that carries one profile given directly to users.')
    group_ids = fields.Many2many('res.groups', string='Groups granted', compute='_compute_group_ids')
    available = fields.Boolean(compute='_compute_group_ids', string='Available in this workspace')
    missing_apps = fields.Char(compute='_compute_group_ids', string='Needs')
    grants_administration = fields.Boolean(compute='_compute_group_ids', string='Administrator level')
    user_count = fields.Integer(compute='_compute_user_count', string='Users')

    _code_unique = models.Constraint('unique(code)', 'A role code can only be used once.')

    # ------------------------------------------------------------------ the groups behind a role
    def _nc_xmlid_groups(self):
        """(groups that exist, external ids that do not) for the standard role's ``group_xmlids``."""
        self.ensure_one()
        found = self.env['res.groups']
        missing = []
        for xmlid in (self.group_xmlids or '').split(','):
            xmlid = xmlid.strip()
            if not xmlid:
                continue
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group and group._name == 'res.groups':
                found |= group
            else:
                missing.append(xmlid)
        return found, missing

    @api.depends('kind', 'group_xmlids', 'custom_group_ids', 'profile_ids',
                 'profile_ids.group_ids', 'profile_ids.active')
    def _compute_group_ids(self):
        admin = self.env.ref(ADMIN_GROUP)
        for role in self:
            if role.kind == 'standard':
                groups, missing = role._nc_xmlid_groups()
            else:
                groups, missing = role.sudo()._nc_custom_groups(), []  # profiles: administrators only
            role.group_ids = groups
            role.available = bool(groups) and not missing
            role.missing_apps = ', '.join(sorted({xmlid.split('.')[0] for xmlid in missing}))
            role.grants_administration = admin in groups.all_implied_ids

    def _compute_user_count(self):
        users = self.env['res.users'].sudo().search([('share', '=', False), ('nc_platform_proxy', '=', False)])
        # the role a person is known by, not every role they cover
        primary = {user.id: user.nc_role_ids for user in users}
        for role in self:
            role.user_count = sum(1 for roles in primary.values() if role in roles)

    # ------------------------------------------------------------------ rules
    @api.model
    def _nc_forbidden_groups(self):
        groups = self.env['res.groups']
        for xmlid in FORBIDDEN_GROUPS:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                groups |= group
        return groups

    _single_profile_unique = models.Constraint('unique(nc_single_profile_id)', 'A profile is carried by one role.')

    @api.constrains('kind', 'custom_group_ids', 'profile_ids')
    def _check_custom_groups(self):
        forbidden = self._nc_forbidden_groups()
        for role in self.filtered(lambda r: r.kind == 'custom'):
            groups = role._nc_custom_groups()
            if not groups and role.nc_single_profile_id:
                # a hidden carrier role follows its one profile; once that profile's application is uninstalled it is
                # empty and grants nothing. Refusing it would make the user's access impossible to edit, ever.
                continue
            if not groups:
                raise ValidationError(self.env._("The role %s needs at least one group.", role.name))
            reaches = (groups | groups.all_implied_ids) & forbidden
            if reaches:
                raise ValidationError(self.env._(
                    "The role %(role)s cannot grant %(groups)s: it would give administration of the workspace.",
                    role=role.name, groups=', '.join(reaches.mapped('display_name'))))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                self._nc_require_administrator()
                if vals.get('kind') == 'standard' or vals.get('group_xmlids') or vals.get('code'):
                    raise AccessError(self.env._("Standard roles are provided by the product."))
                vals['kind'] = 'custom'
                vals['code'] = self._nc_new_code(vals.get('name'))
                vals.pop('nc_single_profile_id', None)     # carrier roles are made by _nc_own_role only
        roles = super().create(vals_list)
        roles._nc_audit('role_define', 'created')
        return roles

    def write(self, vals):
        if not self.env.su:
            self._nc_require_administrator()
            if self.filtered(lambda r: r.kind == 'standard') and set(vals) - _STANDARD_EDITABLE:
                raise AccessError(self.env._(
                    "A standard role is defined by the product: you can rename or archive it, not change its groups."))
            if self.filtered('nc_single_profile_id') and {'custom_group_ids', 'profile_ids'} & set(vals):
                raise AccessError(self.env._("This role carries a profile given directly to users: edit the profile."))
            vals.pop('nc_single_profile_id', None)
            if {'kind', 'code', 'group_xmlids'} & set(vals):
                raise AccessError(self.env._("The type and code of a role cannot be changed."))
        if vals.get('active') is False:
            held = self.env['ncollection.role.assignment'].sudo().search_count(
                [('role_id', 'in', self.filtered(lambda r: r.kind == 'custom').ids)])
            if held:
                raise UserError(self.env._(
                    "This role is still assigned to users. Remove it from them first, then archive it."))
        resync = self.filtered(lambda r: r.kind == 'custom') if {'custom_group_ids', 'profile_ids'} & set(vals) \
            else self.browse()
        before = resync._nc_snapshot_holders()
        result = super().write(vals)
        if resync:
            resync.invalidate_recordset(['group_ids'])
            resync._nc_resync_holders(before)
        if {'custom_group_ids', 'profile_ids', 'active'} & set(vals):
            self._nc_audit('role_define', 'changed')
        return result

    # ------------------------------------------------------------------ R14: profiles, and keeping holders in step
    def _nc_custom_groups(self):
        """A custom role's groups: its loose groups plus the groups of its ACTIVE profiles."""
        self.ensure_one()
        return self.custom_group_ids | self.profile_ids.filtered('active').group_ids

    @api.model
    def _nc_workspace_users(self):
        return self.env['res.users'].sudo().with_context(active_test=False).search(
            [('share', '=', False), ('nc_platform_proxy', '=', False)])

    def _nc_snapshot_holders(self):
        """{role id: its groups now} - taken BEFORE a change, with the roles locked so two concurrent edits of the same
        role cannot each apply their own delta (security review, finding 5)."""
        if not self:
            return {}
        self.env.cr.execute('SELECT id FROM ncollection_role WHERE id IN %s FOR UPDATE', [tuple(self.ids)])
        return {role.id: role.group_ids for role in self.sudo()}

    @api.model
    def _nc_check_grantable(self, groups):
        """Last line before a group is GIVEN to anyone: never a group that reaches administration, even if an
        implication was added after the role or profile was validated (security review, finding 4)."""
        reaches = (groups | groups.all_implied_ids) & self._nc_forbidden_groups()
        if reaches:
            raise AccessError(self.env._(
                "%(groups)s cannot be given through a role: it would give administration of the workspace.",
                groups=', '.join(reaches.mapped('display_name'))))

    def _nc_resync_holders(self, before):
        """After a custom role's groups changed, re-apply it to the users it was GIVEN to (stored assignments, never
        inferred from groups): they gain the new groups, and lose a dropped group only if this assignment added it and
        none of their other assignments brings it. Groups a user had otherwise are kept; legacy assignments
        (provenance unknown) only ever gain."""
        Role = self.sudo()
        Assignment = self.env['ncollection.role.assignment'].sudo()
        log = self.env.get('ncollection.auth.log')
        for role in Role.browse(list(before)):
            old, new = before[role.id], role.group_ids
            added, dropped = new - old, old - new
            if not (added or dropped):
                continue
            self._nc_check_grantable(added)
            assignments = Assignment.search([('role_id', '=', role.id)])
            for assignment in assignments:
                user = assignment.user_id
                give = added - user.all_group_ids
                remove = self.env['res.groups']
                if assignment.provenance_known and dropped:
                    others = Assignment.search([('user_id', '=', user.id), ('id', '!=', assignment.id)])
                    justified = others.role_id.group_ids | new
                    justified |= justified.all_implied_ids
                    remove = (dropped & assignment.granted_group_ids) - justified
                if give or remove:
                    user.write({'group_ids': [(4, g.id) for g in give] + [(3, g.id) for g in remove]})
                assignment.write({'granted_group_ids': [(4, g.id) for g in give] + [(3, g.id) for g in dropped]})
                if log is not None and (give or remove):
                    log._capture_admin('admin_roles_change', actor=self.env.user, target=user, detail=(
                        'role %s re-applied; added: %s; removed: %s' % (
                            role.code, ', '.join(give.mapped('full_name')) or '-',
                            ', '.join(remove.mapped('full_name')) or '-')))
            if log is not None:
                log._capture_admin('admin_roles_change', actor=self.env.user, detail=(
                    'role %s re-applied to %d assigned user(s); role added: %s; role dropped: %s' % (
                        role.code, len(assignments), ', '.join(added.mapped('full_name')) or '-',
                        ', '.join(dropped.mapped('full_name')) or '-')))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_administrator_or_standard(self):
        if not self.env.su:
            self._nc_require_administrator()
            if self.filtered(lambda r: r.kind == 'standard'):
                raise AccessError(self.env._("A standard role cannot be deleted: archive it instead."))

    def unlink(self):
        self._nc_audit('role_define', 'deleted')
        return super().unlink()

    @api.model
    def _nc_require_administrator(self):
        if not self.env.user.has_group(ADMIN_GROUP):
            raise AccessError(self.env._("Only a workspace administrator can manage roles."))
        self.env["ncollection.settings.policy"]._nc_require("roles", "edit")

    @api.model
    def _nc_new_code(self, name):
        base = 'custom_' + ''.join(ch if ch.isalnum() else '_' for ch in (name or 'role').lower())[:40]
        code, n = base, 1
        while self.sudo().with_context(active_test=False).search_count([('code', '=', code)]):
            n += 1
            code = '%s_%d' % (base, n)
        return code

    def _nc_audit(self, event, what):
        log = self.env.get('ncollection.auth.log')
        if log is None:
            return
        for role in self:
            log._capture_admin(event, actor=self.env.user, detail='%s %s (%s)' % (role.kind, what, role.code))

    def action_nc_discover(self):
        """Roles & Permissions list: re-scan the installed applications (the registry load already does it)."""
        return self.env['ncollection.permission.profile'].action_nc_discover()

    def action_view_access_matrix(self):
        """Open the role's access matrix: lines rebuilt from Odoo's access rows (see wizards/role_access_line.py)."""
        self.ensure_one()
        Line = self.env['ncollection.role.access.line']
        Line.search([('role_id', '=', self.id)]).unlink()
        Line.create([{
            'role_id': self.id, 'model_name': row['model'], 'model_label': row['name'],
            'can_read': row['read'], 'can_write': row['write'],
            'can_create': row['create'], 'can_unlink': row['unlink'],
        } for row in self._nc_access_matrix()])
        return {
            'type': 'ir.actions.act_window', 'name': self.env._('Access: %s', self.name),
            'res_model': 'ncollection.role.access.line', 'view_mode': 'list', 'target': 'current',
            'domain': [('role_id', '=', self.id)],
            'views': [(self.env.ref('ncollection_core.view_role_access_line_list').id, 'list')],
            'search_view_id': self.env.ref('ncollection_core.view_role_access_line_search').id,
        }

    def action_view_users(self):
        self.ensure_one()
        users = self.env['res.users'].sudo().search([('share', '=', False), ('nc_platform_proxy', '=', False)])
        holders = users.filtered(lambda user: self in user.nc_role_ids)
        return {
            'type': 'ir.actions.act_window', 'name': self.env._('Users with %s', self.name), 'res_model': 'res.users',
            'view_mode': 'list,form', 'domain': [('id', 'in', holders.ids)],
            'views': [(self.env.ref('ncollection_core.view_workspace_users_list').id, 'list'),
                      (self.env.ref('ncollection_core.view_workspace_users_form').id, 'form')],
        }

    # ------------------------------------------------------------------ the access matrix: read from Odoo, not kept
    def _nc_access_matrix(self):
        """What this role's groups really allow: one row per model that an ACL row of any of them (or of a group they
        imply) opens, with the union of the four rights. Read straight from ``ir.model.access``; nothing is cached or
        copied, so it is exactly what Odoo enforces."""
        self.ensure_one()
        groups = self.group_ids.all_implied_ids
        if not groups:
            return []
        rows = self.env['ir.model.access'].sudo().search([('group_id', 'in', groups.ids), ('active', '=', True)])
        # wizards are not data a person works with
        rows = rows.filtered(lambda access: not access.model_id.transient)
        merged = {}
        for access in rows:
            entry = merged.setdefault(access.model_id.id, {
                'model': access.model_id.model, 'name': access.model_id.name,
                'read': False, 'write': False, 'create': False, 'unlink': False})
            for right in ('read', 'write', 'create', 'unlink'):
                entry[right] = entry[right] or bool(access['perm_' + right])
        return sorted(merged.values(), key=lambda entry: entry['model'])
