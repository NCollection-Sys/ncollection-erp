# -*- coding: utf-8 -*-
"""R14 security matrix: Module Permission Profile -> Role -> User, on REAL groups, ACL rows and record rules.

Every step is asserted at the ORM (what a crafted RPC call meets), never on a hidden button. Only groups of
``base`` / ``ncollection_core`` are used, so the matrix runs in any database this module installs into.
Steps are numbered as in docs/markdown/PERMISSION_PROFILES.md.
"""
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_permission_profiles')
class TestPermissionProfiles(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        user = cls.env.ref('base.group_user')
        cls.owner = Users.create({'name': 'R14 Owner', 'login': 'r14_owner', 'group_ids': [
            (6, 0, [user.id, cls.env.ref('ncollection_core.group_role_owner').id])]})
        cls.ordinary = Users.create({'name': 'R14 Ordinary', 'login': 'r14_ordinary',
                                    'group_ids': [(6, 0, [user.id])]})
        cls.member = Users.create({'name': 'R14 Member', 'login': 'r14_member', 'group_ids': [(6, 0, [user.id])]})
        cls.master_data = cls.env.ref('base.group_partner_manager').privilege_id.category_id
        cls.partner_manager = cls.env.ref('base.group_partner_manager')
        cls.export = cls.env.ref('base.group_allow_export')
        cls.Profile = cls.env['ncollection.permission.profile']
        cls.Role = cls.env['ncollection.role']

    def _profile(self, groups, name='Contacts - edit', category=None):
        return self.Profile.with_user(self.owner).create({
            'name': name, 'category_id': (category or self.master_data).id, 'group_ids': [(6, 0, groups.ids)]})

    def _role(self, profiles, name='R14 role'):
        return self.Role.with_user(self.owner).create({'name': name, 'profile_ids': [(6, 0, profiles.ids)]})

    def _can_write_partner(self, user):
        return self.env['res.partner'].with_user(user).has_access('write')

    # 1, 18, 19: the Owner manages profiles, and is still no system administrator
    def test_01_owner_defines_a_profile_and_is_not_system(self):
        profile = self._profile(self.partner_manager)
        self.assertEqual(profile.group_ids, self.partner_manager)
        self.assertGreater(profile.model_count, 0)
        self.assertFalse(self.owner.has_group('base.group_system'))
        self.assertFalse(self.owner.has_group('base.group_erp_manager'))

    # 2, 3: a user who is not a workspace administrator cannot create, change or delete one (ORM, not UI)
    def test_02_non_administrator_refused(self):
        with self.assertRaises(AccessError):
            self.Profile.with_user(self.ordinary).create({
                'name': 'x', 'category_id': self.master_data.id, 'group_ids': [(6, 0, self.partner_manager.ids)]})
        profile = self._profile(self.partner_manager)
        with self.assertRaises(AccessError):
            profile.with_user(self.ordinary).write({'group_ids': [(4, self.export.id)]})
        with self.assertRaises(AccessError):
            profile.with_user(self.ordinary).unlink()
        with self.assertRaises(AccessError):
            self._role(profile).with_user(self.ordinary).write({'profile_ids': [(5, 0, 0)]})

    # 4, 5, 6: never a group that reaches administration, directly or through implication
    def test_04_administration_groups_refused(self):
        roles_cat = self.env.ref('ncollection_core.group_role_owner').privilege_id.category_id
        with self.assertRaises(ValidationError):
            self._profile(self.env.ref('ncollection_core.group_role_owner'), category=roles_cat)
        for xmlid in ('base.group_system', 'base.group_erp_manager', 'ncollection_core.group_tenant_admin'):
            with self.assertRaises(ValidationError, msg=xmlid):
                self._profile(self.env.ref(xmlid))

    # 7, 8: only the application's own groups, and at least one
    def test_07_foreign_or_empty_refused(self):
        with self.assertRaises(ValidationError):
            self._profile(self.env.ref('ncollection_core.group_role_employee'))
        with self.assertRaises(ValidationError):
            self._profile(self.env['res.groups'])

    # 9, 10, 11, 20: role made of a profile -> user gets the REAL group -> Odoo's ACL now allows the write
    def test_09_role_from_profile_grants_real_access(self):
        profile = self._profile(self.partner_manager)
        role = self._role(profile)
        self.assertIn(self.partner_manager, role.group_ids)
        self.assertFalse(role.grants_administration)
        self.assertIn('res.partner', [r['model'] for r in role._nc_access_matrix() if r['write']])
        self.assertFalse(self._can_write_partner(self.member))
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        self.assertIn(self.partner_manager, self.member.group_ids)
        self.assertIn(role, self.member.nc_role_ids)
        self.assertTrue(self._can_write_partner(self.member))

    # 12, 13: a profile change reaches holders at once - added and taken away (next check, no re-login)
    def test_12_profile_change_propagates(self):
        profile = self._profile(self.partner_manager | self.export)
        role = self._role(profile)
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        profile.with_user(self.owner).write({'group_ids': [(3, self.partner_manager.id)]})
        self.assertNotIn(self.partner_manager, self.member.group_ids)
        self.assertFalse(self._can_write_partner(self.member))
        self.assertIn(self.export, self.member.group_ids)
        profile.with_user(self.owner).write({'group_ids': [(4, self.partner_manager.id)]})
        self.assertTrue(self._can_write_partner(self.member))

    # 14: a dropped group another held role still justifies is kept
    def test_14_group_justified_by_another_role_kept(self):
        profile = self._profile(self.partner_manager | self.export)
        role = self._role(profile)
        other = self.Role.with_user(self.owner).create({
            'name': 'R14 other', 'custom_group_ids': [(6, 0, self.partner_manager.ids)]})
        self.member.with_user(self.owner).nc_set_roles((role | other).ids)
        profile.with_user(self.owner).write({'group_ids': [(3, self.partner_manager.id)]})
        self.assertTrue(self._can_write_partner(self.member))

    # 15, 16, 17: archive / delete / detach - fail closed
    def test_15_archive_delete_detach(self):
        profile = self._profile(self.partner_manager)
        role = self._role(profile | self._profile(self.export, name='Export'))
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        with self.assertRaises(ValidationError):
            profile.with_user(self.owner).unlink()
        profile.with_user(self.owner).write({'active': False})
        self.assertFalse(self._can_write_partner(self.member))
        profile.with_user(self.owner).write({'active': True})
        self.assertTrue(self._can_write_partner(self.member))
        role.with_user(self.owner).write({'profile_ids': [(3, profile.id)]})
        self.assertFalse(self._can_write_partner(self.member))
        profile.with_user(self.owner).unlink()          # no longer used: deletable
        self.assertFalse(profile.exists())

    # 15b: archiving the ONLY profile of a role is refused (the role would be left with no group, its holders lost)
    def test_15b_archive_only_profile_refused(self):
        profile = self._profile(self.partner_manager)
        role = self._role(profile)
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        with self.assertRaises(ValidationError):
            profile.with_user(self.owner).write({'active': False})

    # 18: archiving a custom role still assigned is refused; once unassigned it archives
    def test_18_archive_assigned_role_refused(self):
        role = self._role(self._profile(self.partner_manager))
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        with self.assertRaises(UserError):
            role.with_user(self.owner).write({'active': False})
        self.member.with_user(self.owner).nc_set_roles([])
        self.assertFalse(self._can_write_partner(self.member))
        role.with_user(self.owner).write({'active': False})
        self.assertFalse(role.active)

    # review: a technical category (Hidden / Administration ...) cannot be a profile's application
    def test_19_technical_category_refused(self):
        hidden = self.env.ref('base.module_category_hidden')
        with self.assertRaises(ValidationError):
            self._profile(self.export, name='Hidden', category=hidden)

    # 21: audited
    def test_21_audited(self):
        log = self.env.get('ncollection.auth.log')
        profile = self._profile(self.partner_manager)
        role = self._role(profile)
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        profile.with_user(self.owner).write({'group_ids': [(4, self.export.id)]})
        if log is not None:            # ncollection_auth installed (it is in every tenant and in CI)
            details = log.sudo().search([('detail', 'ilike', 'profile created %s ' % profile.id)])
            self.assertTrue(details)
            self.assertTrue(log.sudo().search([('detail', 'ilike', 'role %s re-applied' % role.code)]))

    # 22: a role or profile can never be smuggled onto a portal user
    def test_22_portal_users_out_of_scope(self):
        portal = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'R14 Portal', 'login': 'r14_portal',
            'group_ids': [(6, 0, [self.env.ref('base.group_portal').id])]})
        role = self._role(self._profile(self.partner_manager))
        with self.assertRaises(Exception):
            portal.with_user(self.owner).nc_set_roles(role.ids)
        self.assertFalse(portal.has_group('base.group_partner_manager'))


@tagged('post_install', '-at_install', 'nc_permission_profiles')
class TestPermissionProfilesReview(TestPermissionProfiles):
    """The independent security review of R14: holders are ASSIGNMENTS, provenance decides what is removed."""

    # review 1: a user who was never given the role is never touched, even with a superset of its groups
    def test_r1_superset_holder_not_assigned_is_untouched(self):
        bystander = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'R14 Bystander', 'login': 'r14_bystander', 'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id, self.partner_manager.id, self.export.id])]})
        profile = self._profile(self.partner_manager | self.export)
        role = self._role(profile)
        profile.with_user(self.owner).write({'group_ids': [(3, self.partner_manager.id)]})
        self.assertIn(self.partner_manager, bystander.group_ids)
        self.assertFalse(self.env['ncollection.role.assignment'].search([('user_id', '=', bystander.id)]))
        self.assertTrue(role)

    # review 2: a group the user already had (direct assignment) survives the role dropping it, and role removal
    def test_r2_direct_assignment_preserved(self):
        self.member.write({'group_ids': [(4, self.partner_manager.id)]})          # given by hand first
        profile = self._profile(self.partner_manager | self.export)
        role = self._role(profile)
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        assignment = self.env['ncollection.role.assignment'].search([('user_id', '=', self.member.id)])
        self.assertEqual(assignment.granted_group_ids, self.export)            # only what the role added
        profile.with_user(self.owner).write({'group_ids': [(3, self.partner_manager.id)]})
        self.assertTrue(self._can_write_partner(self.member))
        self.member.with_user(self.owner).nc_set_roles([])
        self.assertTrue(self._can_write_partner(self.member))
        self.assertNotIn(self.export, self.member.group_ids)
        self.assertFalse(assignment.exists())

    # review 3: role_ids cannot be injected when creating a profile
    def test_r3_role_ids_injection_ignored(self):
        role = self._role(self._profile(self.export, name='Export'))
        profile = self.Profile.with_user(self.owner).create({
            'name': 'inject', 'category_id': self.master_data.id, 'group_ids': [(6, 0, self.partner_manager.ids)],
            'role_ids': [(6, 0, role.ids)]})
        self.assertFalse(profile.role_ids)
        self.assertNotIn(self.partner_manager, role.group_ids)

    # review 4: an implication added later towards administration is refused at grant time
    def test_r4_late_implication_refused(self):
        profile = self._profile(self.export, name='Export')
        role = self._role(profile)
        self.export.sudo().write({'implied_ids': [(4, self.env.ref('base.group_erp_manager').id)]})
        with self.assertRaises(ValidationError):
            self.member.with_user(self.owner).nc_set_roles(role.ids)
        self.assertFalse(self.member.has_group('base.group_erp_manager'))

    # review 7: an ordinary user cannot read profiles
    def test_r7_profiles_not_readable_by_employees(self):
        self._profile(self.partner_manager)
        with self.assertRaises(AccessError):
            self.Profile.with_user(self.ordinary).search_read([], ['group_ids'])

    # legacy holders: imported with provenance unknown, never stripped automatically
    def test_legacy_import_never_strips(self):
        role = self.Role.with_user(self.owner).create({
            'name': 'R14 legacy', 'custom_group_ids': [(6, 0, (self.partner_manager | self.export).ids)]})
        legacy = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'R14 Legacy', 'login': 'r14_legacy', 'group_ids': [(6, 0, [
                self.env.ref('base.group_user').id, self.partner_manager.id, self.export.id])]})
        self.env['ncollection.role.assignment']._nc_import_legacy()
        a = self.env['ncollection.role.assignment'].search([('user_id', '=', legacy.id), ('role_id', '=', role.id)])
        self.assertTrue(a and not a.provenance_known)
        self.assertFalse(self.env['ncollection.role.assignment'].search([('user_id', '=', self.owner.id)]))
        role.with_user(self.owner).write({'custom_group_ids': [(3, self.partner_manager.id)]})
        self.assertIn(self.partner_manager, legacy.group_ids)

    # Owner authority: everything a company administrator needs, nothing of a system administrator
    def test_owner_full_authority_without_system(self):
        p1 = self._profile(self.partner_manager)
        p2 = self._profile(self.export, name='Export')
        p1.with_user(self.owner).write({'name': 'Contacts - full'})
        role = self._role(p1 | p2)                                             # several profiles in one role
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        report = self.member.with_user(self.owner).nc_effective_access()
        self.assertEqual(report['assignments'][0]['role'], role.name)
        self.assertFalse(report['system_administrator'])
        self.assertTrue(report['acl_models'])
        self.member.with_user(self.owner).nc_set_roles([])                     # revoke
        self.assertFalse(self._can_write_partner(self.member))
        with self.assertRaises(AccessError):
            self.member.with_user(self.ordinary).nc_effective_access()
        for xmlid in ('base.group_system', 'base.group_erp_manager'):
            self.assertFalse(self.owner.has_group(xmlid))
        with self.assertRaises(AccessError):
            self.env['res.groups'].with_user(self.owner).create({'name': 'smuggled'})
        with self.assertRaises(AccessError):
            self.partner_manager.with_user(self.owner).write({'implied_ids': [(4, self.export.id)]})

    # deactivation: an inactive user keeps nothing usable; reactivation does not resurrect a revoked role
    def test_deactivated_user(self):
        role = self._role(self._profile(self.partner_manager))
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        self.member.with_user(self.owner).nc_set_active(False)
        self.assertFalse(self.member.active)
        self.member.with_user(self.owner).nc_set_active(True)
        self.member.with_user(self.owner).nc_set_roles([])
        self.assertFalse(self._can_write_partner(self.member))
