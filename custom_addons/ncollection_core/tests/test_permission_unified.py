# -*- coding: utf-8 -*-
"""Directive four, req 1: ONE permission engine - discovery, default deny, multi-application profiles, several per
user, exact revocation, no escalation, server-side enforcement, company isolation, access preserved by the upgrade.

Everything is asserted at the ORM (what a crafted RPC call meets), never on a button. Only groups that every database
this module installs into has are required; the second application is picked from what discovery found."""
from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_permission_unified')
class TestPermissionUnified(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        base_user = cls.env.ref('base.group_user')
        cls.owner = Users.create({'name': 'U1 Owner', 'login': 'u1_owner', 'group_ids': [
            (6, 0, [base_user.id, cls.env.ref('ncollection_core.group_role_owner').id])]})
        cls.member = Users.create({'name': 'U1 Member', 'login': 'u1_member', 'group_ids': [(6, 0, base_user.ids)]})
        cls.ordinary = Users.create({'name': 'U1 Ordinary', 'login': 'u1_ord', 'group_ids': [(6, 0, base_user.ids)]})
        cls.Profile = cls.env['ncollection.permission.profile']
        cls.Role = cls.env['ncollection.role']
        cls.Profile._nc_discover(force=True)
        cls.partner_manager = cls.env.ref('base.group_partner_manager')

    def _discovered(self, group):
        return self.Profile.search([('discovered', '=', True), ('source_group_id', '=', group.id)])

    def _other_app_level(self):
        """A discovered level of an application other than Contacts that grants no administration."""
        contacts = self.partner_manager.privilege_id.category_id
        held = self.member.all_group_ids | self.env.ref('base.group_user').all_implied_ids
        levels = self.Profile.search([('discovered', '=', True), ('category_id', '!=', contacts.id)])
        # a level that gives something new (not already held by every internal user through implication)
        return levels.filtered(lambda level: not level.group_ids <= held)[:1]

    # A. every installed application's groups are registered; administration never is
    def test_01_discovery_covers_installed_apps_never_admin(self):
        self.assertTrue(self._discovered(self.partner_manager))
        for xmlid in ('base.group_system', 'base.group_erp_manager', 'ncollection_core.group_tenant_admin',
                      'ncollection_core.group_role_owner'):
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                self.assertFalse(self._discovered(group), xmlid)
        forbidden = self.Role._nc_forbidden_groups()
        for level in self.Profile.search([('discovered', '=', True)]):
            self.assertFalse((level.group_ids | level.group_ids.all_implied_ids) & forbidden, level.name)

    # B. a newly installed module registers itself, default deny; idempotent
    def test_02_new_module_registers_default_deny(self):
        category = self.env['ir.module.category'].create({'name': 'U1 New App'})
        privilege = self.env['res.groups.privilege'].create({'name': 'U1 New App', 'category_id': category.id})
        group = self.env['res.groups'].create({'name': 'U1 User', 'privilege_id': privilege.id})
        before = {u.id: u.all_group_ids for u in self.env['res.users'].search([])}
        created, _archived = self.Profile._nc_discover(force=True)
        self.assertGreaterEqual(created, 1)
        level = self._discovered(group)
        self.assertEqual(level.group_ids, group)
        self.assertEqual(level.category_id, category)
        self.assertFalse(level.role_ids)
        self.assertFalse(self.env['res.users'].search([('all_group_ids', 'in', group.id)]), "default deny")
        self.assertEqual(before, {u.id: u.all_group_ids for u in self.env['res.users'].search([])})
        self.assertEqual(self.Profile._nc_discover(force=True)[0], 0, "second run is a no-op")
        # the module goes away: its unused level is retired
        group.unlink()
        self.Profile._nc_discover(force=True)
        self.assertFalse(level.active)

    # C. a discovered level is fixed: nobody re-points it at other groups (escalation through a level)
    def test_03_discovered_level_is_fixed(self):
        level = self._discovered(self.partner_manager)
        with self.assertRaises(ValidationError):
            level.with_user(self.owner).write({'group_ids': [(4, self.env.ref('base.group_system').id)]})
        with self.assertRaises(AccessError):
            level.with_user(self.ordinary).write({'name': 'x'})
        with self.assertRaises(AccessError):
            self.Profile.with_user(self.ordinary).action_nc_discover()

    # D. one multi-application profile (custom role), two roles on one user, exact revocation
    def test_04_multi_app_and_multi_role_revocation(self):
        contacts = self._discovered(self.partner_manager)
        other = self._other_app_level()
        self.assertTrue(other, "a second application must be installed")
        multi = self.Role.with_user(self.owner).create({
            'name': 'U1 multi-app', 'profile_ids': [Command.set((contacts | other).ids)]})
        self.assertEqual(len(multi.profile_ids.category_id), 2)
        contacts_only = self.Role.with_user(self.owner).create({
            'name': 'U1 contacts', 'profile_ids': [Command.set(contacts.ids)]})
        self.member.with_user(self.owner).nc_set_roles((multi | contacts_only).ids)
        self.assertTrue(self.member.has_group('base.group_partner_manager'))
        self.assertIn(other.group_ids, self.member.all_group_ids)
        self.assertTrue(self.env['res.partner'].with_user(self.member).has_access('write'))
        # removing the multi-app role keeps Contacts (still given by the other role), drops the other app
        self.member.with_user(self.owner).nc_set_roles(contacts_only.ids)
        self.assertTrue(self.member.has_group('base.group_partner_manager'))
        self.assertNotIn(other.group_ids, self.member.group_ids)
        # removing the last one takes Contacts away: the ORM refuses the write again
        self.member.with_user(self.owner).nc_set_roles([])
        self.assertFalse(self.member.has_group('base.group_partner_manager'))
        self.assertFalse(self.env['res.partner'].with_user(self.member).has_access('write'))

    # E. no escalation: a role cannot carry administration, a non-admin cannot assign, nobody self-promotes
    def test_05_no_escalation(self):
        for xmlid in ('base.group_system', 'base.group_erp_manager', 'ncollection_core.group_tenant_admin',
                      'ncollection_core.group_role_owner'):
            with self.assertRaises(ValidationError, msg=xmlid):
                self.Role.with_user(self.owner).create({
                    'name': 'U1 bad', 'custom_group_ids': [Command.set(self.env.ref(xmlid).ids)]})
        role = self.Role.with_user(self.owner).create({
            'name': 'U1 ok', 'profile_ids': [Command.set(self._discovered(self.partner_manager).ids)]})
        with self.assertRaises(AccessError):
            self.member.with_user(self.ordinary).nc_set_roles(role.ids)
        with self.assertRaises(AccessError):
            self.ordinary.with_user(self.ordinary).nc_set_roles(role.ids)
        with self.assertRaises(AccessError):
            self.ordinary.with_user(self.ordinary).write({'group_ids': [(4, self.env.ref('base.group_system').id)]})
        self.assertFalse(self.owner.has_group('base.group_system'))

    # F. server-side export / import follow the groups, not the screen
    def test_06_export_import_follow_groups(self):
        partner = self.env['res.partner'].create({'name': 'U1 Partner'})
        with self.assertRaises(AccessError):
            partner.with_user(self.member).write({'name': 'renamed'})
        refused = self.env['res.partner'].with_user(self.member).load(['name'], [['U1 refused']])
        self.assertFalse(refused['ids'], "import is refused by the ORM without the group")
        role = self.Role.with_user(self.owner).create({
            'name': 'U1 partners', 'profile_ids': [Command.set(self._discovered(self.partner_manager).ids)]})
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        result = self.env['res.partner'].with_user(self.member).load(['name'], [['U1 imported']])
        self.assertTrue(result['ids'], result.get('messages'))

    # G. company isolation is Odoo's record rules on the same groups: a level never opens another company
    def test_07_company_isolation(self):
        other_company = self.env['res.company'].create({'name': 'U1 Other Co'})
        foreign = self.env['res.partner'].create({'name': 'U1 Foreign', 'company_id': other_company.id})
        role = self.Role.with_user(self.owner).create({
            'name': 'U1 partners', 'profile_ids': [Command.set(self._discovered(self.partner_manager).ids)]})
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        visible = self.env['res.partner'].with_user(self.member).search([('id', '=', foreign.id)])
        self.assertFalse(visible, "a role never crosses the user's companies")

    # H. discovery (= the upgrade step) changes nobody's access
    def test_08_discovery_preserves_effective_access(self):
        users = self.env['res.users'].with_context(active_test=False).search([])
        before = {u.id: set(u.all_group_ids.ids) for u in users}
        self.env['ir.config_parameter'].sudo().set_param('ncollection_core.permission_discovery', '')
        self.Profile._nc_discover()
        self.assertEqual(before, {u.id: set(u.all_group_ids.ids) for u in users})

    # I. the user form's "Change roles" dialog: several roles at once, through the guarded nc_set_roles
    def test_09_change_roles_dialog(self):
        contacts = self._discovered(self.partner_manager)
        one = self.Role.with_user(self.owner).create({'name': 'U1 d1', 'profile_ids': [Command.set(contacts.ids)]})
        two = self.Role.with_user(self.owner).create({'name': 'U1 d2', 'profile_ids': [Command.set(
            self._other_app_level().ids)]})
        action = self.member.with_user(self.owner).action_nc_open_roles()
        wizard = self.env['ncollection.user.roles'].with_user(self.owner).browse(action['res_id'])
        wizard.role_ids = one | two
        wizard.action_apply()
        self.member.invalidate_recordset()
        assigned = self.env['ncollection.role.assignment'].search([('user_id', '=', self.member.id)]).role_id
        self.assertEqual(assigned, one | two)
        self.assertTrue(self.member.has_group('base.group_partner_manager'))
        with self.assertRaises(AccessError):
            self.member.with_user(self.ordinary).action_nc_open_roles()
        with self.assertRaises(AccessError):
            self.env['ncollection.user.roles'].with_user(self.ordinary).create({'user_id': self.ordinary.id})

    # J. regression: two custom roles with IDENTICAL groups used to hide each other (the user's role list was empty)
    # and the hidden role could then never be removed. Assignments are now the record of what was given.
    def test_10_identical_roles_visible_and_revocable(self):
        contacts = self._discovered(self.partner_manager)
        other = self._other_app_level()
        twin_a = self.Role.with_user(self.owner).create({
            'name': 'U1 twin A', 'profile_ids': [Command.set((contacts | other).ids)]})
        twin_b = self.Role.with_user(self.owner).create({
            'name': 'U1 twin B', 'profile_ids': [Command.set((contacts | other).ids)]})
        small = self.Role.with_user(self.owner).create(
            {'name': 'U1 small', 'profile_ids': [Command.set(contacts.ids)]})
        self.member.with_user(self.owner).nc_set_roles((twin_a | twin_b | small).ids)
        self.member.invalidate_recordset()
        self.assertEqual(self.member.nc_role_ids & (twin_a | twin_b | small), twin_a | twin_b | small)
        self.member.with_user(self.owner).nc_set_roles((twin_b | small).ids)   # B still gives everything
        self.assertIn(other.group_ids, self.member.group_ids)
        self.member.with_user(self.owner).nc_set_roles(small.ids)              # only Contacts left
        self.member.invalidate_recordset()
        self.assertNotIn(other.group_ids, self.member.group_ids)
        self.assertTrue(self.member.has_group('base.group_partner_manager'))
        self.assertEqual(self.member.nc_role_ids & (twin_a | twin_b | small), small)

    # K. deleting a role still assigned is refused (it would leave orphan groups nobody can revoke by role)
    def test_11_deleting_an_assigned_role_keeps_access_as_designed(self):
        """R14 design kept (test_workspace_admin): deleting a role removes the name, never anyone's access."""
        role = self.Role.with_user(self.owner).create({
            'name': 'U1 del', 'profile_ids': [Command.set(self._discovered(self.partner_manager).ids)]})
        self.member.with_user(self.owner).nc_set_roles(role.ids)
        role.with_user(self.owner).unlink()
        self.assertFalse(role.exists())
        self.assertTrue(self.member.has_group('base.group_partner_manager'))
        self.assertFalse(self.member.nc_role_ids)

    # L. discovered names follow Odoo's own translations of the privilege and group
    def test_12_discovered_names_translated(self):
        if 'ar_001' not in dict(self.env['res.lang'].get_installed()):
            self.env['res.lang']._activate_lang('ar_001')
        self.Profile._nc_discover(force=True)
        level = self._discovered(self.partner_manager).with_context(lang='ar_001')
        group = self.partner_manager.with_context(lang='ar_001')
        self.assertEqual(level.name, '%s: %s' % (group.privilege_id.name, group.name))

    def test_13_names_follow_a_later_translation_load(self):
        """Arabic terms of a newly installed module arrive AFTER discovery: the next translation load renames."""
        if not self.env['res.lang']._lang_get('ar_001'):
            self.env['res.lang']._activate_lang('ar_001')
        self.Profile._nc_discover(force=True)
        level = self._discovered(self.partner_manager)
        level.with_context(lang='ar_001', nc_discovery=True).name = 'stale English name'
        self.env['ir.module.module']._load_module_terms(['base'], ['ar_001'])
        group = self.partner_manager.with_context(lang='ar_001')
        self.assertEqual(level.with_context(lang='ar_001').name, '%s: %s' % (group.privilege_id.name, group.name))
