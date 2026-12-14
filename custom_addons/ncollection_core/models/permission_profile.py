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
import logging

from odoo import api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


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
    # Directive four, req 1 - AUTOMATIC DISCOVERY. One read-only "discovered" profile per permission group of every
    # installed business application, kept in step on every registry load (so a module installed by the platform's
    # loader registers itself with no click). Discovered profiles are DEFAULT DENY: nobody holds one until an
    # administrator puts it in a role. Same model as hand-made profiles - one engine, one screen.
    discovered = fields.Boolean(readonly=True, copy=False, index=True,
                                help="Found automatically from an installed application; its group is fixed.")
    source_group_id = fields.Many2one('res.groups', readonly=True, copy=False, ondelete='set null', index=True,
                                      string='Discovered from')
    nc_retired = fields.Boolean(readonly=True, copy=False,
                                help="Archived by discovery because its application was removed "
                                     "(an administrator's own archiving is kept).")

    # Directive five, req 01 - ONE READY-MADE TEMPLATE PER APPLICATION: the application's complete permission level
    # (every top access group of the app that does not hand over administration), editable, duplicable, restorable.
    # A template is a definition only: nobody holds it until it is put in a role or given to a user (default deny).
    nc_template = fields.Boolean('Application template', readonly=True, copy=False, index=True)
    nc_template_group_ids = fields.Many2many(
        'res.groups', 'ncollection_permission_profile_template_rel', 'profile_id', 'group_id', readonly=True,
        copy=False, string='Original groups', help='What the template was generated with; Restore puts these back.')
    nc_template_modified = fields.Boolean(compute='_compute_template_modified', string='Customised')
    user_count = fields.Integer(compute='_compute_user_count', string='Users (direct)')

    _source_group_unique = models.Constraint('unique(source_group_id)',
                                             'An application access level is discovered once.')

    @api.depends('group_ids', 'nc_template_group_ids')
    def _compute_template_modified(self):
        for profile in self:
            profile.nc_template_modified = bool(profile.nc_template and
                                                profile.group_ids != profile.nc_template_group_ids)

    def _compute_user_count(self):
        """Users holding the profile directly (through its carrier role): two queries for the whole list."""
        ids = [pid for pid in self.ids if isinstance(pid, int)]
        roles = self.env['ncollection.role'].sudo().with_context(active_test=False).search(
            [('nc_single_profile_id', 'in', ids)]) if ids else self.env['ncollection.role']
        counts = dict(self.env['ncollection.role.assignment'].sudo()._read_group(
            [('role_id', 'in', roles.ids)], ['role_id'], ['__count'])) if roles else {}
        by_profile = {role.nc_single_profile_id.id: counts.get(role, 0) for role in roles}
        for profile in self:
            profile.user_count = by_profile.get(profile.id, 0)

    def _nc_own_role(self):
        """The hidden custom role that carries this profile when it is given straight to a user (created once)."""
        self.ensure_one()
        Role = self.env['ncollection.role'].sudo().with_context(active_test=False)
        role = Role.search([('nc_single_profile_id', '=', self.id)], limit=1)
        if not role:
            role = Role.create({'name': self.name, 'kind': 'custom', 'profile_ids': [(6, 0, self.ids)],
                                'nc_single_profile_id': self.id, 'sequence': 1000,
                                'code': Role._nc_new_code('profile_%s' % self.id)})
        return role

    def action_nc_restore_template(self):
        """Put back the groups the application template was generated with."""
        self._nc_require_administrator()
        for profile in self.filtered('nc_template'):
            profile.write({'group_ids': [(6, 0, profile.nc_template_group_ids.ids)]})
        return True

    def copy_data(self, default=None):
        vals_list = super().copy_data(default)
        for profile, vals in zip(self, vals_list):
            if 'name' not in (default or {}):
                vals['name'] = self.env._('%s (copy)', profile.name)
        return vals_list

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
            if not self.env.su:
                for key in ('discovered', 'source_group_id', 'nc_retired', 'nc_template', 'nc_template_group_ids'):
                    vals.pop(key, None)
        profiles = super().create(vals_list)
        if not self.env.context.get('nc_discovery'):   # discovery is not an administrator's act
            profiles._nc_audit('created')
        return profiles

    def write(self, vals):
        if not self.env.su:
            self._nc_require_administrator()
            if self.filtered('discovered') and {'group_ids', 'category_id'} & set(vals):
                raise ValidationError(self.env._(
                    "A discovered access level mirrors one group of an installed application; create your own "
                    "access level to combine groups."))
            vals.pop('discovered', None)
            vals.pop('source_group_id', None)
            vals.pop('nc_retired', None)
            vals.pop('nc_template', None)
            vals.pop('nc_template_group_ids', None)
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
        # the hidden carrier role (profile given straight to users) is not a role the administrator sees: it never
        # blocks by itself; it blocks only while users still hold the profile, and that is said in those words
        Role = self.env['ncollection.role'].sudo().with_context(active_test=False)
        carriers = Role.search([('nc_single_profile_id', 'in', self.ids)])
        held = self.filtered('user_count')
        if held:
            raise ValidationError(self.env._(
                "%(profiles)s is still given to users: take it away from them first, or archive it.",
                profiles=', '.join(held.mapped('name'))))
        used = self.filtered(lambda p: p.role_ids - carriers)
        if used:
            raise ValidationError(self.env._(
                "%(profiles)s is still used by %(roles)s: take it out of those roles first, or archive it.",
                profiles=', '.join(used.mapped('name')), roles=', '.join((used.role_ids - carriers).mapped('name'))))
        carriers.unlink()                                  # unused carriers go with their profile

    def unlink(self):
        self._nc_audit('deleted')
        return super().unlink()

    # ------------------------------------------------------------------ automatic discovery
    @api.model
    def _nc_refresh_names(self):
        """Name every discovered level in every installed language from Odoo's own translated privilege and
        group names. Called by discovery and after every translation load (ir.module.module._load_module_terms):
        on install the module's Arabic terms arrive AFTER discovery ran, so a name built then stayed English."""
        langs = [code for code, _name in self.env['res.lang'].get_installed() if code != 'en_US']
        profiles = self.sudo().with_context(active_test=False).search(
            [('discovered', '=', True), ('source_group_id', '!=', False)])
        for profile in profiles:
            for lang in langs:
                group = profile.source_group_id.with_context(lang=lang)
                name = '%s: %s' % (group.privilege_id.name, group.name)
                if profile.with_context(lang=lang).name != name:
                    profile.with_context(lang=lang, nc_discovery=True).name = name
        # directive five: the application templates too, while their name is still the generated one (a template the
        # customer renamed keeps its name)
        templates = self.sudo().with_context(active_test=False, lang='en_US').search(
            [('nc_template', '=', True), ('category_id', '!=', False)])
        for profile in templates:
            if profile.name != '%s - complete' % profile.category_id.name:
                continue
            for lang in langs:
                env = profile.with_context(lang=lang).env
                name = env._('%s - complete', profile.category_id.with_context(lang=lang).name)
                # only while that language still shows the untranslated generated name: a rename is never undone
                if profile.with_context(lang=lang).name == profile.name and name != profile.name:
                    profile.with_context(lang=lang, nc_discovery=True).name = name

    @api.model
    def _nc_discovery_signature(self):
        self.env.cr.execute(
            "SELECT md5(coalesce(string_agg(name, ',' ORDER BY name), '')) FROM ir_module_module "
            "WHERE state = 'installed'")
        return self.env.cr.fetchone()[0]

    @api.model
    def _nc_discover(self, force=False):
        """Register every permission group of every installed business application as a discovered profile.

        Idempotent, and a no-op unless the set of installed modules changed (``force`` skips that check). A group
        that reaches administration, or of a technical category, is never offered. A discovered profile whose group
        is gone (application uninstalled) and that no role uses is archived. Returns (created, archived)."""
        Param = self.env['ir.config_parameter'].sudo()
        signature = self._nc_discovery_signature()
        if not force and Param.get_param('ncollection_core.permission_discovery') == signature:
            return 0, 0
        # one worker at a time: every worker runs this on registry load (no duplicate levels)
        self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext('ncollection_core.permission_discovery'))")
        Profile = self.sudo().with_context(active_test=False, nc_discovery=True)
        forbidden = self.env['ncollection.role']._nc_forbidden_groups()
        technical = self._nc_technical_categories()
        # user types (internal / portal / public) and the product's standard roles are not application access levels
        for xmlid in ('base.module_category_user_type', 'ncollection_core.module_category_ncollection_roles'):
            category = self.env.ref(xmlid, raise_if_not_found=False)
            if category:
                technical |= category
        existing = {p.source_group_id.id: p for p in Profile.search([('discovered', '=', True)]) if p.source_group_id}
        vals, seen = [], set()
        for group in self.env['res.groups'].sudo().search([('privilege_id.category_id', '!=', False)]):
            category = group.privilege_id.category_id
            if category in technical or (group | group.all_implied_ids) & forbidden:
                continue
            seen.add(group.id)
            profile = existing.get(group.id)
            if profile:
                if not profile.active and profile.nc_retired:   # its application is back
                    profile.write({'active': True, 'nc_retired': False})
                continue
            vals.append({
                'name': '%s: %s' % (group.privilege_id.name, group.name), 'category_id': category.id,
                'group_ids': [(6, 0, group.ids)], 'discovered': True, 'source_group_id': group.id,
                'sequence': 100})
        vals += self._nc_template_vals(seen, technical, forbidden)
        created = Profile
        for one in vals:   # one by one: a group refused by the checks is skipped and logged, never blocks the rest
            try:
                with self.env.cr.savepoint():
                    created |= Profile.create(one)
            except Exception:   # noqa: BLE001 - logged, discovery continues
                _logger.warning('permission discovery: group %s not offered', one.get('source_group_id'),
                                exc_info=True)
        if created or force:
            Profile._nc_refresh_names()
        stale = Profile.search([('discovered', '=', True), ('active', '=', True)]).filtered(
            lambda p: p.source_group_id.id not in seen and not p.role_ids)
        if stale:
            stale.write({'active': False, 'nc_retired': True})
        Param.set_param('ncollection_core.permission_discovery', signature)
        return len(created), len(stale)

    @api.model
    def _nc_template_vals(self, seen, technical, forbidden):
        """One template per application that has offered groups and no template yet: the app's TOP groups (those no
        other offered group of the same app implies), i.e. its complete level short of administration."""
        Groups = self.env['res.groups'].sudo()
        offered = Groups.browse(list(seen))
        have = set(self.sudo().with_context(active_test=False).search([('nc_template', '=', True)]).category_id.ids)
        vals = []
        for category in offered.privilege_id.category_id:
            if category.id in have or category in technical:
                continue
            groups = offered.filtered(lambda g: g.privilege_id.category_id == category)
            top = groups.filtered(lambda g: not any(g in other.all_implied_ids for other in groups - g))
            if not top or (top | top.all_implied_ids) & forbidden:
                continue
            vals.append({'name': self.env._('%s - complete', category.name), 'category_id': category.id,
                         'group_ids': [(6, 0, top.ids)], 'nc_template': True,
                         'nc_template_group_ids': [(6, 0, top.ids)], 'sequence': 1,
                         'description': self.env._('Ready-made template: every permission of %s short of '
                                                   'administration. Edit, duplicate or restore it.', category.name)})
        return vals

    @api.model
    def action_nc_discover(self):
        """Button on Roles & Permissions: re-scan the installed applications now."""
        self._nc_require_administrator()
        created, archived = self._nc_discover(force=True)
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'success', 'sticky': False,
            'message': self.env._("%(new)s new access level(s) found, %(old)s retired.", new=created, old=archived)}}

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
