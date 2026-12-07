# -*- coding: utf-8 -*-
"""R14 - the first of three layers: Module Permission Profile -> Role -> User.

A MODULE PERMISSION PROFILE is a named access level for ONE application ("Sales - read only", "Inventory - full"),
made of that application's own REAL ``res.groups``. It is not a permission engine: Odoo's ACL rows
(``ir.model.access``) and record rules behind those groups decide everything, exactly as they do for a group given
by hand. A ROLE (``ncollection.role``) is composed of profiles (plus, for compatibility, loose groups); a USER holds
roles, which are themselves derived from the groups the user holds (``res.users.nc_role_ids``).

Guarantees, enforced here at the ORM whichever way the call arrives:
  * a profile only carries groups of ITS application (privilege -> category), so "Sales - read" cannot smuggle an
    Accounting right;
  * never a group that hands over administration (``role.FORBIDDEN_GROUPS``, on the transitive closure), so neither
    a profile nor a role built from it can ever reach ``base.group_system``;
  * only a workspace administrator (``group_tenant_admin`` + the Settings policy) defines profiles;
  * a change to a profile reaches the users at once: every holder of every role using it gains the new groups and
    loses the dropped ones (unless another role they hold still justifies them) - fail closed, never a stale grant;
  * a profile a role still uses cannot be deleted (archive it, or take it out of the role first);
  * every create / change / delete is in the administrative audit.
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PermissionProfile(models.Model):
    _name = 'ncollection.permission.profile'
    _description = 'Module permission profile'
    _order = 'category_id, sequence, name, id'

    name = fields.Char(required=True, translate=True)
    description = fields.Text(translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    category_id = fields.Many2one(
        'ir.module.category', string='Application', required=True, ondelete='restrict', index=True,
        help="The application this profile gives access to. Only its own access groups can be chosen.")
    group_ids = fields.Many2many(
        'res.groups', 'ncollection_permission_profile_group_rel', 'profile_id', 'group_id', string='Access groups',
        help="Real Odoo access groups of the application; their access rights and record rules decide what is "
             "allowed.")
    role_ids = fields.Many2many(
        'ncollection.role', 'ncollection_role_profile_rel', 'profile_id', 'role_id', string='Used by roles',
        readonly=True)
    model_count = fields.Integer(compute='_compute_model_count', string='Models reachable')
    allowed_group_ids = fields.Many2many('res.groups', compute='_compute_allowed_group_ids',
                                         string='Groups of this application')

    # ------------------------------------------------------------------ helpers
    @api.model
    def _nc_app_groups(self, category):
        """Every group of the application: those of its privileges (sub-categories included), plus the groups WITHOUT
        a privilege that the application's own modules define (Odoo 19 leaves e.g. Accounting's read-only and
        bookkeeper groups without one; without them a profile could not say "Accounting - read only").
        ``base`` is never one of those modules: its unprivileged groups are technical (developer mode,
        multi-company...). The administration closure is still refused by ``_check_groups``."""
        Groups = self.env['res.groups'].sudo()
        groups = Groups.search([('privilege_id.category_id', 'child_of', category.id)])
        modules = self.env['ir.module.module'].sudo().search(
            [('category_id', 'child_of', category.id), ('state', '=', 'installed'), ('name', '!=', 'base')])
        if modules:
            ids = self.env['ir.model.data'].sudo().search([
                ('model', '=', 'res.groups'), ('module', 'in', modules.mapped('name'))]).mapped('res_id')
            groups |= Groups.browse(ids).filtered(lambda g: not g.privilege_id)
        return groups

    @api.depends('category_id')
    def _compute_allowed_group_ids(self):
        for profile in self:
            profile.allowed_group_ids = self._nc_app_groups(profile.category_id) if profile.category_id \
                else self.env['res.groups']

    def _compute_model_count(self):
        Access = self.env['ir.model.access'].sudo()
        for profile in self:
            groups = profile.group_ids | profile.group_ids.all_implied_ids
            rows = Access.search([('group_id', 'in', groups.ids), ('active', '=', True)]) if groups else Access
            profile.model_count = len(rows.filtered(lambda a: not a.model_id.transient).mapped('model_id'))

    # ------------------------------------------------------------------ rules
    @api.constrains('category_id', 'group_ids')
    def _check_groups(self):
        forbidden = self.env['ncollection.role']._nc_forbidden_groups()
        for profile in self:
            if profile.category_id & self._nc_technical_categories():
                raise ValidationError(self.env._(
                    "A profile is for one business application; %s is a technical category.",
                    profile.category_id.name))
            if not profile.group_ids:
                raise ValidationError(self.env._("The profile %s needs at least one access group.", profile.name))
            foreign = profile.group_ids - self._nc_app_groups(profile.category_id)
            if foreign:
                raise ValidationError(self.env._(
                    "The profile %(profile)s gives access to %(app)s only; %(groups)s belong to another application.",
                    profile=profile.name, app=profile.category_id.name,
                    groups=', '.join(foreign.mapped('display_name'))))
            reaches = (profile.group_ids | profile.group_ids.all_implied_ids) & forbidden
            if reaches:
                raise ValidationError(self.env._(
                    "The profile %(profile)s cannot grant %(groups)s: it would give administration of the workspace.",
                    profile=profile.name, groups=', '.join(reaches.mapped('display_name'))))

    @api.model
    def _nc_technical_categories(self):
        """Hidden / technical / administration categories and their children: they gather many apps' helper groups."""
        cats = self.env['ir.module.category']
        for xmlid in ('base.module_category_hidden', 'base.module_category_administration',
                      'base.module_category_usability', 'base.module_category_extra_tools'):
            cat = self.env.ref(xmlid, raise_if_not_found=False)
            if cat:
                cats |= cat
        return cats and self.env['ir.module.category'].sudo().search([('id', 'child_of', cats.ids)])

    @api.model
    def _nc_require_administrator(self):
        self.env['ncollection.role']._nc_require_administrator()

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            self._nc_require_administrator()
        for vals in vals_list:
            vals.pop('role_ids', None)          # composition is made on the role (review finding 3)
        profiles = super().create(vals_list)
        profiles._nc_audit('created')
        return profiles

    def write(self, vals):
        if not self.env.su:
            self._nc_require_administrator()
        vals.pop('role_ids', None)                      # composition is edited on the role, never from here
        roles = self.role_ids if ('group_ids' in vals or 'active' in vals) else self.env['ncollection.role']
        before = roles._nc_snapshot_holders()
        result = super().write(vals)
        if roles:
            roles.invalidate_recordset(['group_ids'])
            roles._check_custom_groups()        # a role may not be left with no group (archiving its only profile)
            roles._nc_resync_holders(before)
        if {'group_ids', 'active', 'category_id'} & set(vals):
            self._nc_audit('changed')
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_used(self):
        if not self.env.su:
            self._nc_require_administrator()
        used = self.filtered('role_ids')
        if used:
            raise ValidationError(self.env._(
                "%(profiles)s is still used by %(roles)s: take it out of those roles first, or archive it.",
                profiles=', '.join(used.mapped('name')), roles=', '.join(used.role_ids.mapped('name'))))

    def unlink(self):
        self._nc_audit('deleted')
        return super().unlink()

    def _nc_audit(self, what):
        log = self.env.get('ncollection.auth.log')
        if log is None:
            return
        for profile in self:
            log._capture_admin('role_define', actor=self.env.user, detail='profile %s %s (%s: %s)' % (
                what, profile.id, profile.category_id.name, ', '.join(profile.group_ids.mapped('full_name'))))

    def action_view_access_matrix(self):
        """The models this profile reaches, read from Odoo's own access rows (the role matrix, one profile)."""
        self.ensure_one()
        role = self.env['ncollection.role'].new({'name': self.name, 'kind': 'custom',
                                                 'custom_group_ids': [(6, 0, self.group_ids.ids)]})
        rows = role._nc_access_matrix()
        Line = self.env['ncollection.role.access.line']
        return {
            'type': 'ir.actions.act_window', 'name': self.env._('Access: %s', self.name),
            'res_model': 'ncollection.role.access.line', 'view_mode': 'list', 'target': 'current',
            'domain': [('id', 'in', Line.create([{
                'profile_id': self.id, 'model_name': r['model'], 'model_label': r['name'], 'can_read': r['read'],
                'can_write': r['write'], 'can_create': r['create'], 'can_unlink': r['unlink']} for r in rows]).ids)],
            'views': [(self.env.ref('ncollection_core.view_role_access_line_list').id, 'list')],
        }
