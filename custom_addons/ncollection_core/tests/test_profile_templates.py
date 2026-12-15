# -*- coding: utf-8 -*-
"""Directive five, req 01: one ready-made, editable template per installed application; several profiles given
straight to one user through the same role engine; effective access explains each source; no escalation."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_permission_profiles')
class TestProfileTemplates(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        base_user = cls.env.ref('base.group_user')
        cls.owner = Users.create({'name': 'D5 Owner', 'login': 'd5_owner', 'group_ids': [
            (6, 0, [base_user.id, cls.env.ref('ncollection_core.group_role_owner').id])]})
        cls.member = Users.create({'name': 'D5 Member', 'login': 'd5_member', 'group_ids': [(6, 0, base_user.ids)]})
        cls.Profile = cls.env['ncollection.permission.profile']
        cls.Profile._nc_discover(force=True)
        cls.partner_manager = cls.env.ref('base.group_partner_manager')
        cls.export = cls.env.ref('base.group_allow_export')

    def _templates(self):
        return self.Profile.search([('nc_template', '=', True)])

    def test_01_every_application_with_offered_groups_has_one_template(self):
        offered = self.Profile.search([('discovered', '=', True)]).category_id
        templates = self._templates()
        self.assertTrue(templates)
        self.assertEqual(set(templates.category_id.ids), set(offered.ids) & set(templates.category_id.ids))
        missing = offered - templates.category_id
        # an application is left without a template only when its top level would reach administration
        forbidden = self.env['ncollection.role']._nc_forbidden_groups()
        for cat in missing:
            groups = self.Profile.search([('discovered', '=', True), ('category_id', '=', cat.id)]).group_ids
            top = groups.filtered(lambda g: not any(g in o.all_implied_ids for o in groups - g))
            self.assertTrue((top | top.all_implied_ids) & forbidden, cat.name)
        self.assertEqual(len(templates), len(templates.category_id), "one template per application")

    def test_02_template_is_complete_and_holds_no_administration(self):
        forbidden = self.env['ncollection.role']._nc_forbidden_groups()
        for t in self._templates():
            closure = t.group_ids | t.group_ids.all_implied_ids
            self.assertFalse(closure & forbidden, t.name)
            app = self.Profile.search([('discovered', '=', True), ('category_id', '=', t.category_id.id)]).group_ids
            self.assertTrue(app <= closure, "%s does not include every level of its app" % t.name)

    def test_03_discovery_is_idempotent(self):
        before = len(self._templates())
        self.Profile._nc_discover(force=True)
        self.Profile._nc_discover(force=True)
        self.assertEqual(len(self._templates()), before)

    def test_04_template_edit_duplicate_restore(self):
        t = self._templates().filtered(lambda p: len(p.group_ids) >= 1)[:1]
        self.assertTrue(t)
        original = t.nc_template_group_ids
        lower = (t.group_ids.all_implied_ids & self.Profile._nc_app_groups(t.category_id))[:1]
        if lower:
            t.with_user(self.owner).write({'group_ids': [(6, 0, lower.ids)]})
            self.assertTrue(t.nc_template_modified)
            t.with_user(self.owner).action_nc_restore_template()
            self.assertEqual(t.group_ids, original)
            self.assertFalse(t.nc_template_modified)
        copy = t.with_user(self.owner).copy()
        self.assertFalse(copy.nc_template)
        self.assertEqual(copy.group_ids, t.group_ids)
        with self.assertRaises(AccessError):
            t.with_user(self.member).action_nc_restore_template()
        # a template cannot be switched to another application's groups, nor flagged by a client
        t.with_user(self.owner).write({'nc_template_group_ids': [(5, 0, 0)]})
        self.assertEqual(t.nc_template_group_ids, original)

    def test_05_template_is_default_deny(self):
        Assignment = self.env['ncollection.role.assignment']
        for t in self._templates():
            self.assertEqual(t.user_count, 0)
        self.assertFalse(Assignment.search([('user_id', '=', self.member.id)]))

    def test_06_several_profiles_on_one_user_and_their_removal(self):
        contacts = self.Profile.with_user(self.owner).create({
            'name': 'D5 Contacts', 'category_id': self.partner_manager.privilege_id.category_id.id,
            'group_ids': [(6, 0, self.partner_manager.ids)]})
        other = self._templates().filtered(lambda p: p.category_id != contacts.category_id)[:1]
        self.assertFalse(self.member.has_group('base.group_partner_manager'))
        self.member.with_user(self.owner).nc_set_profiles((contacts | other).ids)
        self.member.invalidate_recordset()
        self.assertEqual(self.member.nc_profile_ids, contacts | other)
        self.assertTrue(self.member.has_group('base.group_partner_manager'))
        self.assertFalse(self.member.nc_role_ids.filtered('nc_single_profile_id'), "carrier roles stay hidden")
        access = self.member.with_user(self.owner).nc_effective_access()
        self.assertIn('profile', {a['source'] for a in access['assignments']})
        self.member.with_user(self.owner).nc_set_profiles(other.ids)
        self.member.invalidate_recordset()
        self.assertFalse(self.member.has_group('base.group_partner_manager'))
        self.assertEqual(self.member.nc_profile_ids, other)

    def test_07_member_cannot_give_profiles(self):
        t = self._templates()[:1]
        with self.assertRaises(AccessError):
            self.member.with_user(self.member).nc_set_profiles(t.ids)

    def test_08_carrier_role_cannot_be_re_pointed(self):
        contacts = self.Profile.with_user(self.owner).create({
            'name': 'D5 C2', 'category_id': self.partner_manager.privilege_id.category_id.id,
            'group_ids': [(6, 0, self.partner_manager.ids)]})
        role = contacts.sudo()._nc_own_role()
        with self.assertRaises(AccessError):
            role.with_user(self.owner).write({'custom_group_ids': [(4, self.export.id)]})
        with self.assertRaises(ValidationError):
            contacts.with_user(self.owner).write({'group_ids': [(4, self.env.ref('base.group_system').id)]})

    def test_09_templates_are_named_in_arabic_unless_renamed(self):
        if not self.env['res.lang']._lang_get('ar_001'):
            self.env['res.lang']._activate_lang('ar_001')
        self.Profile._nc_refresh_names()
        templates = self._templates()
        self.assertTrue(templates)
        for template in templates.with_context(lang='ar_001'):
            self.assertIn('الصلاحيات الكاملة', template.name)
        renamed = templates[:1]
        renamed.with_context(lang='ar_001').name = 'اسمنا'
        self.Profile._nc_refresh_names()
        self.assertEqual(renamed.with_context(lang='ar_001').name, 'اسمنا', 'a rename is never undone')

    def test_10_a_profile_given_then_taken_back_can_be_deleted(self):
        profile = self.Profile.with_user(self.owner).create({
            'name': 'D5 deletable', 'category_id': self.partner_manager.privilege_id.category_id.id,
            'group_ids': [(6, 0, self.partner_manager.ids)]})
        self.member.with_user(self.owner).nc_set_profiles(profile.ids)
        self.assertEqual(profile.user_count, 1)
        with self.assertRaises(ValidationError):
            profile.with_user(self.owner).unlink()
        self.member.with_user(self.owner).nc_set_profiles([])
        profile.invalidate_recordset(['user_count'])
        self.assertEqual(profile.user_count, 0)
        carrier = self.env['ncollection.role'].with_context(active_test=False).search(
            [('nc_single_profile_id', '=', profile.id)])
        self.assertTrue(carrier)
        profile.with_user(self.owner).unlink()
        self.assertFalse(carrier.exists())

    def test_20_refused_caller_leaves_no_carrier_role(self):
        """Review M6: authorisation runs BEFORE the hidden carrier role is created, on every path."""
        Role = self.env['ncollection.role'].with_context(active_test=False)
        profile = self.Profile.with_user(self.owner).create({
            'name': 'D5 M6 profile', 'category_id': self.partner_manager.privilege_id.category_id.id,
            'group_ids': [(6, 0, self.partner_manager.ids)]})
        before = Role.search_count([('nc_single_profile_id', '=', profile.id)])
        self.assertEqual(before, 0)
        # direct RPC-style calls by a user without the right
        with self.assertRaises(AccessError):
            self.member.with_user(self.member).nc_set_profiles(profile.ids)
        with self.assertRaises(AccessError):
            self.member.with_user(self.member)._nc_profile_roles(profile)
        # the two wizards
        Wizard = self.env['ncollection.user.roles'].with_user(self.member)
        with self.assertRaises(AccessError):
            Wizard.create({'user_id': self.member.id, 'profile_ids': [(6, 0, profile.ids)]}).action_apply()
        self.assertEqual(Role.search_count([('nc_single_profile_id', '=', profile.id)]), 0,
                         'a refused caller must not leave a carrier role behind')
        # the authorised path still creates exactly one, and deleting the unused profile removes it
        self.member.with_user(self.owner).nc_set_profiles(profile.ids)
        self.assertEqual(Role.search_count([('nc_single_profile_id', '=', profile.id)]), 1)
        self.member.with_user(self.owner).nc_set_profiles([])
        profile.with_user(self.owner).unlink()
        self.assertEqual(Role.search_count([('nc_single_profile_id', '=', profile.id)]), 0, 'no orphan role')

    def test_21_a_profile_of_an_uninstalled_application_can_still_be_removed(self):
        """Owner directive (synthetic module proof): after an application is uninstalled its groups are gone, so the
        profile it gave a user is empty. Removing it from the user must still work, and it grants nothing meanwhile."""
        app_group = self.env['res.groups'].create({
            'name': 'Probe user', 'privilege_id': self.partner_manager.privilege_id.id})
        profile = self.Profile.create({
            'name': 'D5 probe profile', 'category_id': self.partner_manager.privilege_id.category_id.id,
            'group_ids': [(6, 0, app_group.ids)]})
        self.member.with_user(self.owner).nc_set_profiles(profile.ids)
        self.assertIn(app_group, self.member.all_group_ids)
        app_group.unlink()                                  # what uninstalling the application does to its groups
        self.member.invalidate_recordset()
        self.member.with_user(self.owner).nc_set_profiles([])
        self.assertFalse(self.member.nc_profile_ids)
