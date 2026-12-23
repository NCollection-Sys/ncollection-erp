# -*- coding: utf-8 -*-
"""Workspace user administration on ``res.users`` (roles, activation, password reset), ONE implementation.

The Workspace Administration screens and the platform's Tenant Administration (through
``ncollection.admin.service``) both end up in the methods below, so a rule such as "the last Administrator cannot
be removed" or "a reset is audited" exists once. Whether the caller may use them is decided by the caller's own
rights (the ORM ACL on ``res.users``, plus the guards here), never by who built the screen.

Roles (``ncollection.role``) are a VIEW of the groups a user holds, not a second store: ``nc_role_ids`` is computed
from ``all_group_ids`` and its inverse adds / removes real groups, so a role change takes effect through Odoo's own
access control and cannot drift from it.

Passwords: a reset sets the password through the ORM (hashed by Odoo, policy checked), marks the account "must
change on next sign-in" and returns a generated one-time password to the CALLER only. The password is never written to
a log, an audit row, a chatter message or any record of ours; the audit says a reset happened, by whom and to whom.
"""
import re
import secrets

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .role import ADMIN_GROUP

_OWNER_GROUP = 'ncollection_core.group_role_owner'
USERNAME_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{2,63}')
# no look-alikes (0 O 1 l I)
_LOWER, _UPPER, _DIGIT = 'abcdefghjkmnpqrstuvwxyz', 'ABCDEFGHJKLMNPQRSTUVWXYZ', '23456789'
_SYMBOL = '-_.@#'
TEMP_PASSWORD_LENGTH = 16
MIN_EXPLICIT_PASSWORD = 10


def generate_password(length=TEMP_PASSWORD_LENGTH):
    """A random password from the system CSPRNG with at least one of each class."""
    chars = [secrets.choice(_LOWER), secrets.choice(_UPPER), secrets.choice(_DIGIT), secrets.choice(_SYMBOL)]
    alphabet = _LOWER + _UPPER + _DIGIT + _SYMBOL
    chars += [secrets.choice(alphabet) for _i in range(length - len(chars))]
    secrets.SystemRandom().shuffle(chars)
    return ''.join(chars)


class ResUsers(models.Model):
    _inherit = 'res.users'

    nc_role_ids = fields.Many2many(
        'ncollection.role', string='Roles', compute='_compute_nc_role_ids', inverse='_inverse_nc_role_ids',
        compute_sudo=True, help="The workspace roles this user holds. Derived from the user's access groups.")
    nc_role_summary = fields.Char(string='Role', compute='_compute_nc_role_ids', compute_sudo=True)
    # Directive five, req 01/03: module permission profiles given STRAIGHT to the user (several at once). Each is
    # carried by the profile's hidden one-profile role, so it is the same assignment engine as roles.
    nc_profile_ids = fields.Many2many(
        'ncollection.permission.profile', string='Permission profiles', compute='_compute_nc_role_ids',
        inverse='_inverse_nc_profile_ids', compute_sudo=True,
        help='Module permission profiles given directly to this user, on top of the roles.')
    nc_must_change_password = fields.Boolean(
        string='Must change password', copy=False, readonly=True,
        help="Set by a password reset: the next sign-in is sent to a page that makes the person choose their own "
             "password before anything else opens.")

    # ------------------------------------------------------------------ roles as a view of the groups
    def _nc_held_roles(self):
        """The roles whose groups this user holds in full (a role needing an application that is absent is skipped)."""
        self.ensure_one()
        held = self.env['ncollection.role']
        if self.share:
            return held
        mine = self.sudo().all_group_ids
        for role in self.env['ncollection.role'].sudo().search([], limit=200):
            if role.available and role.group_ids <= mine:
                held |= role
        return held

    @api.model
    def _nc_primary_roles(self, held):
        """``held`` without the roles another held role already includes (Sales User beside Sales Manager)."""
        primary = self.env['ncollection.role']
        for role in held:
            mine = role.group_ids
            covered = any(
                other != role and mine <= other.group_ids.all_implied_ids
                and not (other.group_ids.all_implied_ids <= mine.all_implied_ids
                         and (other.sequence, other.id) > (role.sequence, role.id))   # equal roles: one survives
                for other in held)
            if not covered:
                primary |= role
        return primary

    def _nc_current_roles(self, held=None):
        """The roles this user is shown with, and which a role change compares against: STANDARD roles derived from
        the groups (as before), CUSTOM roles from the stored assignments - the record of what was given.
        Deriving custom roles from groups hid them whenever another role covered the same groups (two custom roles
        with identical groups hid each other), and a hidden role could then never be removed
        (directive four, req 1)."""
        self.ensure_one()
        held = self._nc_held_roles() if held is None else held
        assigned = self.env['ncollection.role.assignment'].sudo().search([('user_id', '=', self.id)]).role_id
        return self._nc_primary_roles(self._nc_own_standard_roles(held)) | assigned.filtered('active')

    def _nc_base_groups(self):
        """What this user holds WITHOUT the permission profiles given straight to them (closure included)."""
        self.ensure_one()
        given = self.env['ncollection.role.assignment'].sudo().search(
            [('user_id', '=', self.id), ('role_id.nc_single_profile_id', '!=', False)])
        base = self.sudo().group_ids - given.granted_group_ids
        return base | base.all_implied_ids

    def _nc_own_standard_roles(self, held):
        """The standard roles in ``held`` that do not appear only because of a profile given to the user. Giving the
        Point of Sale Administrator level makes the groups of the role Point of Sale Manager complete: counting that
        role as given would keep the level for ever after the profile is taken back."""
        base = self._nc_base_groups()
        return held.filtered(lambda role: role.kind == 'standard' and role.group_ids <= base)

    @api.depends('group_ids', 'all_group_ids')
    def _compute_nc_role_ids(self):
        for user in self:
            current = user._nc_current_roles() if user.id else self.env['ncollection.role']
            primary = current.filtered(lambda r: not r.nc_single_profile_id)
            user.nc_role_ids = primary
            user.nc_profile_ids = current.nc_single_profile_id
            user.nc_role_summary = ', '.join(primary.mapped('name'))

    def _inverse_nc_role_ids(self):
        for user in self:
            kept = user.sudo()._nc_current_roles().filtered('nc_single_profile_id')
            user._nc_apply_roles(user.nc_role_ids.filtered(lambda r: not r.nc_single_profile_id) | kept)

    def _inverse_nc_profile_ids(self):
        for user in self:
            roles = user.sudo()._nc_current_roles().filtered(lambda r: not r.nc_single_profile_id)
            user._nc_apply_roles(roles | user._nc_profile_roles(user.nc_profile_ids))

    def _nc_profile_roles(self, profiles):
        # authorise BEFORE the hidden carrier role is created (review M6): the same rule nc_set_roles applies, on
        # the groups the profiles grant, so a refused caller leaves no role behind even outside a rolled-back request
        if profiles:
            self.env['ncollection.settings.policy']._nc_require('users', 'edit')
            for user in self:
                user._nc_check_role_change_allowed(self.env['ncollection.role'].browse())
                if not (self.env.su and self.env.uid == SUPERUSER_ID) and not self.env.user.has_group(ADMIN_GROUP):
                    if profiles.sudo().group_ids - self.env.user.all_group_ids:
                        raise AccessError(self.env._(
                            'You cannot give a role that carries rights you do not have yourself.'))
        Role = self.env['ncollection.role'].sudo()
        for profile in profiles.sudo():
            Role |= profile._nc_own_role()
        return Role

    def nc_set_profiles(self, profile_ids):
        """Make profile_ids the directly given profiles of these users (keeps their roles)."""
        self.env['ncollection.settings.policy']._nc_require('users', 'edit')
        profiles = self.env['ncollection.permission.profile'].browse(profile_ids).exists()
        for user in self:
            roles = user.sudo()._nc_current_roles().filtered(lambda r: not r.nc_single_profile_id)
            user._nc_apply_roles(roles | user._nc_profile_roles(profiles))
        return True

    def nc_set_roles(self, role_ids):
        """Make ``role_ids`` the roles of these users (public: the workspace user form and the platform service)."""
        self.env['ncollection.settings.policy']._nc_require('users', 'edit')  # unified Settings policy
        roles = self.env['ncollection.role'].browse(role_ids).exists()
        for user in self:
            user._nc_apply_roles(roles)
        return True

    def _nc_apply_roles(self, wanted):
        """Add the groups of the roles added, remove those only a removed role justified. Real groups, nothing else."""
        self.ensure_one()
        if self.share or self.nc_platform_proxy or self.sudo().login == '__system__' \
                or (self.sudo().login or '').endswith('@ncollection.internal'):
            raise UserError(self.env._("Roles apply to the workspace's own users only."))
        Role = self.env['ncollection.role'].sudo()
        self._nc_check_role_change_allowed(Role.browse())          # who may touch roles at all, even for a no-op
        # serialise role changes of this user, and against edits of the roles involved (review LOW 3/4)
        self.env.cr.execute("SELECT id FROM res_users WHERE id = %s FOR UPDATE", [self.id])
        involved = (wanted | self.sudo().nc_role_ids).ids
        if involved:
            self.env.cr.execute("SELECT id FROM ncollection_role WHERE id IN %s FOR UPDATE", [tuple(involved)])
        wanted = Role.browse(wanted.ids)
        held = self._nc_held_roles()
        current = self._nc_current_roles(held)
        have = held - (held.filtered(lambda r: r.kind == 'standard') - self._nc_own_standard_roles(held))
        added, removed = wanted - have, current - wanted
        Assignment = self.env['ncollection.role.assignment'].sudo()
        mine = {a.role_id.id: a for a in Assignment.search([('user_id', '=', self.id)])}
        if not added and not removed:
            self._nc_record_assignments(wanted, mine, self.all_group_ids)
            return
        unavailable = added.filtered(lambda role: not role.available)
        if unavailable:
            raise UserError(self.env._(
                "%(roles)s cannot be given here: the application it needs is not part of this workspace (%(apps)s).",
                roles=', '.join(unavailable.mapped('name')),
                apps=', '.join(filter(None, unavailable.mapped('missing_apps')))))
        self._nc_check_role_change_allowed(added | removed)
        keep = self.env['res.groups']
        for role in wanted:
            keep |= role.group_ids
        # the user type is never a role's to take while a kept role still needs it
        user_type = self.env.ref('base.group_user') & (keep | keep.all_implied_ids)
        to_add = self.env['res.groups']
        for role in added:
            to_add |= role.group_ids
        # A kept role that only IMPLIES a group does not justify holding it directly: the group stays in effect through
        # that role and must go with it (User, raised to Administrator, then cleared: nothing may be left behind).
        to_remove = self.env['res.groups']
        moved = self.env['res.groups']      # added by a removed role, now justified only by a kept given role
        for role in removed:
            assignment = mine.get(role.id)
            if role.kind == 'custom' and assignment and assignment.provenance_known:
                # only what this assignment added: a group the user had otherwise stays (review finding 2)
                to_remove |= assignment.granted_group_ids - keep - user_type
                moved |= assignment.granted_group_ids & keep
            else:
                # CRM Manager and Sales Manager are the same rights, and only one of them is shown: it stands for both
                closure = role.group_ids | role.group_ids.all_implied_ids
                theirs = role.group_ids
                for other in (held - wanted).filtered(lambda r: r.kind == 'standard'):
                    if other.group_ids | other.group_ids.all_implied_ids == closure:
                        theirs |= other.group_ids
                to_remove |= theirs - keep - user_type
                # a level given while this role held its group answers for that group from now on
                moved |= (theirs & keep & self.sudo().group_ids) - self.env.ref('base.group_user')
        moved -= wanted.filtered(lambda role: role.kind == 'standard').group_ids
        if removed and not wanted.filtered(lambda role: role.grants_administration) \
                and any(role.grants_administration for role in removed):
            self._nc_check_not_last_administrator()
        custom_added = self.env['res.groups']
        for role in added.filtered(lambda r: r.kind == 'custom'):
            custom_added |= role.group_ids
        Role._nc_check_grantable(custom_added)
        before = self.all_group_ids
        # a wanted role may hold its groups only through a group that now goes (Administrator implies User): give them
        # directly, and record them as granted by it
        left = (self.sudo().group_ids - to_remove) | to_add
        lost = keep - left - left.all_implied_ids
        to_add |= lost
        self.sudo().write({'group_ids': [(4, group.id) for group in to_add] + [(3, group.id) for group in to_remove]})
        self._nc_record_assignments(wanted, mine, before - lost - moved)
        # searched again: a level given together with a standard role is new, and must not own that role's groups
        for assignment in Assignment.search([('user_id', '=', self.id)]):
            if assignment.role_id.kind == 'custom':
                own = assignment.role_id.group_ids
                assignment.granted_group_ids |= (lost | moved) & own
                # a group a standard role now gives stays when the profile goes
                for role in added.filtered(lambda r: r.kind == 'standard'):
                    assignment.granted_group_ids -= role.group_ids
        self._nc_audit(
            'admin_roles_change', "added: %s; removed: %s" % (
                ', '.join(self._nc_audit_role(role) for role in added) or '-',
                ', '.join(self._nc_audit_role(role) for role in removed) or '-'))

    @api.model
    def _nc_audit_role(self, role):
        """The role's code; for a level given straight to a user also its readable name (application: level)."""
        profile = role.nc_single_profile_id
        return '%s (%s)' % (role.code, profile.with_context(lang='en_US').name) if profile else role.code

    def _nc_record_assignments(self, wanted, mine, before):
        """Keep the stored custom-role assignments equal to the roles asked for; ``before`` = the user's groups before
        this change, so ``granted`` holds only what the role ADDED."""
        Assignment = self.env['ncollection.role.assignment'].sudo()
        for role in wanted.filtered(lambda r: r.kind == 'custom'):
            if role.id not in mine:
                Assignment.create({'user_id': self.id, 'role_id': role.id,
                                   'granted_group_ids': [(6, 0, (role.group_ids - before).ids)]})
        stale = [a.id for role_id, a in mine.items() if role_id not in wanted.ids]
        Assignment.browse(stale).unlink()

    # ------------------------------------------------------------------ R14: effective access, explained
    def nc_effective_access(self):
        """How this user's access is made up - for the administrator, read-only. Returns, per source, the groups:
        custom-role assignments (with provenance), standard roles held, groups held directly that no role explains
        (legacy / hand-given: kept, never removed automatically), the implied closure, and what Odoo then enforces
        (ACL rows, record rules, companies)."""
        self.ensure_one()
        if not self.env.user.has_group(ADMIN_GROUP):
            raise AccessError(self.env._("Only a workspace administrator can inspect access."))
        user = self.sudo()
        Assignment = self.env['ncollection.role.assignment'].sudo()
        assignments = Assignment.search([('user_id', '=', user.id)])
        standard = user._nc_held_roles().filtered(lambda r: r.kind == 'standard')
        explained = assignments.role_id.group_ids | standard.group_ids
        explained |= explained.all_implied_ids
        direct = user.group_ids - explained - self.env.ref('base.group_user')
        closure = user.all_group_ids
        acl = self.env['ir.model.access'].sudo().search([('group_id', 'in', closure.ids), ('active', '=', True)])
        rules = self.env['ir.rule'].sudo().search(['|', ('groups', 'in', closure.ids), ('global', '=', True)])
        return {
            'user': user.display_name,
            'assignments': [{'role': a.role_id.name, 'source': 'profile' if a.role_id.nc_single_profile_id else 'role',
                             'groups': a.role_id.group_ids.mapped('full_name'),
                             'added_by_role': a.granted_group_ids.mapped('full_name'),
                             'provenance_known': a.provenance_known} for a in assignments],
            'standard_roles': [{'role': r.name, 'groups': r.group_ids.mapped('full_name')} for r in standard],
            'direct_groups': direct.mapped('full_name'),
            'effective_groups': closure.mapped('full_name'),
            'system_administrator': user.has_group('base.group_system'),
            'acl_models': len(acl.mapped('model_id')),
            'record_rules': len(rules),
            'companies': user.company_ids.mapped('name'),
        }

    def _nc_check_role_change_allowed(self, roles):
        """Only an administrator hands out (or takes away) administration, and nobody hands out a group they lack."""
        actor = self.env.user
        if self.env.su and self.env.uid == SUPERUSER_ID:
            return                                          # the platform service path authorised the caller itself
        if actor.has_group(ADMIN_GROUP):
            return
        if not actor.has_group('base.group_erp_manager'):
            raise AccessError(self.env._("You are not allowed to change roles."))
        if any(role.grants_administration for role in roles) or self.sudo().has_group(ADMIN_GROUP):
            raise AccessError(self.env._("Only a workspace administrator can change administrator roles."))
        missing = self.env['res.groups']
        for role in roles:
            missing |= role.group_ids - actor.all_group_ids
        if missing:
            raise AccessError(self.env._("You cannot give a role that carries rights you do not have yourself."))

    def _nc_check_not_last_administrator(self):
        owner = self.env.ref(_OWNER_GROUP)
        others = self.sudo().search_count([
            ('id', 'not in', self.ids), ('active', '=', True), ('share', '=', False),
            ('nc_platform_proxy', '=', False), ('all_group_ids', 'in', owner.id)])
        if not others:
            raise ValidationError(self.env._("You cannot remove the last workspace Administrator."))

    # ------------------------------------------------------------------ activation
    def nc_set_active(self, active):
        """Activate or deactivate. Deactivation keeps every guard of ``action_ncollection_deactivate`` (not yourself,
        not the last Owner); activation is limited by the plan's user count like any new user."""
        self.env['ncollection.settings.policy']._nc_require('users', 'edit')  # unified Settings policy
        for user in self:
            if user.share or user.nc_platform_proxy:
                raise UserError(self.env._("Only the workspace's own users can be activated or deactivated here."))
        if active:
            if not (self.env.su and self.env.uid == SUPERUSER_ID) and not self.env.user.has_group(ADMIN_GROUP):
                raise AccessError(self.env._("Only a workspace administrator can activate users."))
            for user in self:
                if user.login == '__system__' or user.login.endswith('@ncollection.internal'):
                    raise UserError(self.env._("That account is not managed here."))
            self.sudo().write({'active': True})
            self.env['res.users']._ncollection_check_user_limit()
            self._nc_audit('admin_user_activate', 'activated')
            return True
        if self.env.su and self.env.uid == SUPERUSER_ID:
            owner = self.env.ref(_OWNER_GROUP)
            for user in self:
                if owner in user.all_group_ids:
                    user._nc_check_not_last_administrator()
            self.sudo().write({'active': False})
        else:
            self.action_ncollection_deactivate()
        self._nc_audit('admin_user_deactivate', 'deactivated')
        return True

    # ------------------------------------------------------------------ profile
    def nc_update_profile(self, name=None, email=None, login=None, phone=None, lang=None):
        """Change the details of ONE workspace user: name, contact email, username (directive five, R03: validated,
        unique, never a protected / platform account), phone and language. Never the groups (roles have their own
        guarded path)."""
        self.env['ncollection.settings.policy']._nc_require('users', 'edit')  # unified Settings policy
        self.ensure_one()
        self._nc_check_password_target()                    # the same rule as a reset: who may act on this account
        changes = {}
        if name is not None:
            if not name.strip():
                raise UserError(self.env._("A user needs a name."))
            changes['name'] = name.strip()[:128]
        if email is not None:
            email = email.strip()
            if email and '@' not in email:
                raise UserError(self.env._("Please enter a valid email address."))
            changes['email'] = email or False
        if login is not None and login != self.login:
            login = login.strip()
            if not USERNAME_RE.fullmatch(login):
                raise UserError(self.env._(
                    'The username cannot be an email address. Use 3-64 letters, digits, dots, dashes or underscores.'))
            if self.login == '__system__' or (self.login or '').endswith('@ncollection.internal') \
                    or self.id == SUPERUSER_ID:
                raise UserError(self.env._("That account is not managed here."))
            # case-insensitive but literal: '_' and '%' are allowed in a username and must not act as wildcards
            literal = login.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            if self.sudo().with_context(active_test=False).search_count([('login', '=ilike', literal),
                                                                         ('id', '!=', self.id)]):
                raise UserError(self.env._("The username %s is already used.", login))
            changes['login'] = login
        if phone is not None:
            changes['phone'] = (phone or '').strip()[:64] or False
        if lang is not None:
            if lang not in dict(self.env['res.lang'].get_installed()):
                raise UserError(self.env._("That language is not installed."))
            changes['lang'] = lang
        # only what really changes is written and audited; the username keeps its old value in the trail (never a
        # secret: no password, no token)
        current = self.sudo()
        changes = {k: v for k, v in changes.items() if (current[k] or False) != (v or False)}
        if changes:
            detail = ', '.join(sorted(changes))
            if 'login' in changes:
                detail += ' (username %s -> %s)' % (current.login, changes['login'])
            current.write(changes)
            self._nc_audit('admin_user_update', 'updated: %s' % detail)
        return True

    # ------------------------------------------------------------------ password reset
    def nc_reset_password(self, new_password=None, must_change=True):
        """Set a new password for this ONE user and return it when it was generated, so the caller can hand it over.

        ``new_password`` None  -> a temporary password is generated and returned (this is the only time it exists in
        clear). Otherwise the explicit password is used (policy checked) and nothing is returned.
        """
        self.env['ncollection.settings.policy']._nc_require('users', 'edit')  # unified Settings policy
        self.ensure_one()
        self._nc_check_password_target()
        if new_password is not None and not isinstance(new_password, str):
            raise UserError(self.env._("Malformed request."))
        explicit = bool(new_password)
        if explicit:
            if len(new_password) < MIN_EXPLICIT_PASSWORD:
                raise UserError(self.env._("A password needs at least %s characters.", MIN_EXPLICIT_PASSWORD))
            password = new_password
        else:
            password = generate_password()
        self.sudo().write({'password': password, 'nc_must_change_password': bool(must_change)})
        # an API key issued before the reset must not outlive it
        self.env['res.users.apikeys'].sudo().search([('user_id', 'in', self.ids)]).unlink()
        self._nc_audit('admin_password_reset', 'set by administrator (%s, %s)' % (
            'chosen' if explicit else 'temporary', 'change required' if must_change else 'no forced change'))
        return None if explicit else password

    def _nc_check_password_target(self):
        actor = self.env.user
        for user in self:
            if user.share or user.nc_platform_proxy:
                raise UserError(self.env._("Passwords are managed here for the workspace's own users only."))
            if self.env.su and self.env.uid == SUPERUSER_ID:
                continue
            if not actor.has_group(ADMIN_GROUP):
                if (not actor.has_group('base.group_erp_manager') or user.sudo().has_group(ADMIN_GROUP)
                        or user.sudo().all_group_ids - actor.all_group_ids):
                    raise AccessError(self.env._("Only a workspace administrator can reset this password."))

    def _nc_clear_must_change(self):
        """The person has chosen their own password: lift the flag (called by the change-password page only)."""
        self.sudo().write({'nc_must_change_password': False})

    # ------------------------------------------------------------------ buttons of the workspace screens
    def action_nc_open_reset_password(self):
        self.ensure_one()
        self._nc_check_password_target()
        wizard = self.env['ncollection.user.reset.password'].create({'user_id': self.id})
        return {
            'type': 'ir.actions.act_window', 'name': self.env._('Reset password'),
            'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def action_nc_open_roles(self):
        """The user form's "Change roles" dialog (applied by the guarded ``nc_set_roles``)."""
        self.ensure_one()
        self.env['ncollection.role']._nc_require_administrator()
        if self.share or self.nc_platform_proxy:
            raise UserError(self.env._("Roles apply to the workspace's own users only."))
        current = self.sudo()._nc_current_roles()
        wizard = self.env['ncollection.user.roles'].create({
            'user_id': self.id, 'role_ids': [(6, 0, current.filtered(lambda r: not r.nc_single_profile_id).ids)],
            'profile_ids': [(6, 0, current.nc_single_profile_id.ids)]})
        return {
            'type': 'ir.actions.act_window', 'name': self.env._('Change roles'),
            'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new',
        }

    def action_nc_open_edit(self):
        """The user form's Edit dialog (details + roles + profiles), applied by the guarded public methods."""
        self.ensure_one()
        self.env['ncollection.settings.policy']._nc_require('users', 'edit')
        self._nc_check_password_target()            # who may act on this account (protected / admin targets)
        wizard = self.env['ncollection.user.edit'].create(self.env['ncollection.user.edit']._nc_defaults_for(self))
        return {'type': 'ir.actions.act_window', 'name': self.env._('Edit user'), 'res_model': wizard._name,
                'res_id': wizard.id, 'view_mode': 'form', 'target': 'new'}

    def action_nc_activate(self):
        return self.nc_set_active(True)

    # ------------------------------------------------------------------ audit
    def _nc_audit(self, event, detail):
        log = self.env.get('ncollection.auth.log')
        if log is None:
            return
        elevated = self.env.uid == SUPERUSER_ID           # only code can be here; a client-sent context cannot
        actor = None if elevated else self.env.user
        actor_ref = self.env.context.get('nc_platform_actor') if elevated else None
        for user in self:
            log._capture_admin(event, actor=actor, target=user, detail=detail, actor_ref=actor_ref)

    # ------------------------------------------------------------------ creation
    @api.model
    def _nc_create_workspace_user(self, name, login, email=None, role_ids=(), password=None, must_change=True):
        """Create an internal user with the given roles in THIS workspace; returns (user, generated_password|None).

        The plan's seat limit is checked here explicitly, because a superuser call (the platform service) is exempt
        in ``create`` and must not become a way around the plan.
        """
        self.env['ncollection.settings.policy']._nc_require('users', 'edit')  # unified Settings policy
        name, login = (name or '').strip(), (login or '').strip()
        if not name or not login:
            raise UserError(self.env._("A user needs a name and a username."))
        if not USERNAME_RE.fullmatch(login):
            raise UserError(self.env._(
                "The username cannot be an email address. Use 3-64 letters, digits, dots, dashes or underscores, "
                "such as sara.m."))
        if self.sudo().with_context(active_test=False).search_count([('login', '=', login)]):
            raise ValidationError(self.env._("The username '%s' is already taken.", login))
        roles = self.env['ncollection.role'].sudo().browse(role_ids).exists()
        if password is not None and not isinstance(password, str):
            raise UserError(self.env._("Malformed request."))
        explicit = bool(password)
        # A platform administrator's entry proxy adds users exactly as the platform's Users & Access does: a generated
        # temporary password the person must change at first sign-in, never one the proxy chose (that would be a
        # credential the platform knows and that outlives the session - the rule of _nc_refuse_credentials_from_proxy).
        proxy = self._nc_actor_is_platform_proxy()
        if proxy and explicit:
            raise AccessError(self.env._(
                "A platform administrator session cannot set passwords. Leave the temporary password: the person "
                "sets their own at first sign-in."))
        if explicit and len(password) < MIN_EXPLICIT_PASSWORD:
            raise UserError(self.env._("A password needs at least %s characters.", MIN_EXPLICIT_PASSWORD))
        secret = password or generate_password()
        vals = {
            'name': name, 'login': login, 'email': email or False,
            'group_ids': [(4, self.env.ref('base.group_user').id)],
            'nc_must_change_password': True if proxy else bool(must_change),
        }
        if proxy:
            user = self.sudo().create(vals)
            # The one password write a proxy causes: generated here, server side, and forced to change.
            user.with_user(SUPERUSER_ID).write({'password': secret})
        else:
            # Delegated: the Owner is a business administrator (group_tenant_admin), not base.group_erp_manager,
            # so res.users create is performed server-side after the wizard's ACL gate (Option A).
            user = self.sudo().create(dict(vals, password=secret))
        self.env['res.users']._ncollection_check_user_limit()
        if roles:
            user._nc_apply_roles(roles)
        user._nc_audit('admin_user_create', 'created with roles: %s' % (', '.join(roles.mapped('code')) or '-'))
        return user, (None if explicit else secret)
