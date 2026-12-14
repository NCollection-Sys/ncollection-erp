# -*- coding: utf-8 -*-
"""Directive five, R03: the workspace Owner edits a user's details and access in one dialog; every write goes
through the guarded methods; protected accounts, duplicates and non-administrators are refused at the ORM."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_permission_profiles')
class TestUserEdit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        base_user = cls.env.ref('base.group_user')
        cls.owner = Users.create({'name': 'E Owner', 'login': 'e_owner', 'group_ids': [
            (6, 0, [base_user.id, cls.env.ref('ncollection_core.group_role_owner').id])]})
        cls.member = Users.create({'name': 'E Member', 'login': 'e_member', 'group_ids': [(6, 0, base_user.ids)]})
        cls.other = Users.create({'name': 'E Other', 'login': 'e_other', 'group_ids': [(6, 0, base_user.ids)]})
        cls.Profile = cls.env['ncollection.permission.profile']
        pm = cls.env.ref('base.group_partner_manager')
        cls.contacts = cls.Profile.create({'name': 'E Contacts', 'category_id': pm.privilege_id.category_id.id,
                                           'group_ids': [(6, 0, pm.ids)]})

    def _dialog(self, user, actor=None):
        action = user.with_user(actor or self.owner).action_nc_open_edit()
        return self.env['ncollection.user.edit'].with_user(actor or self.owner).browse(action['res_id'])

    def test_01_owner_edits_details_and_access_in_one_save(self):
        wizard = self._dialog(self.member)
        self.assertEqual(wizard.login, 'e_member')
        wizard.write({'name': 'Edited Member', 'login': 'edited.member', 'email': 'm@example.com',
                      'phone': '+971 4 000', 'profile_ids': [(6, 0, self.contacts.ids)]})
        wizard.action_apply()
        self.member.invalidate_recordset()
        self.assertEqual((self.member.name, self.member.login, self.member.email),
                         ('Edited Member', 'edited.member', 'm@example.com'))
        self.assertEqual(self.member.phone, '+971 4 000')
        self.assertTrue(self.member.has_group('base.group_partner_manager'))
        self.assertEqual(self.member.nc_profile_ids, self.contacts)
        # the change is audited when the audit module is there
        log = self.env.get('ncollection.auth.log')
        if log is not None:
            entry = log.sudo().search([('event_type', '=', 'admin_user_update')], order='id desc', limit=1)
            self.assertIn('username e_member -> edited.member', entry.detail)
            self.assertNotIn('lang', entry.detail, 'only what changed is audited')

    def test_02_duplicate_or_email_username_refused(self):
        with self.assertRaises(UserError):
            self.member.with_user(self.owner).nc_update_profile(login='e_other')
        with self.assertRaises(UserError):
            self.member.with_user(self.owner).nc_update_profile(login='x@example.com')
        # '_' is a literal character, not a wildcard: a_b is free even though axb exists (security review L5)
        self.member.sudo().login = 'axb'
        self.member.with_user(self.owner).nc_update_profile(login='a_b')
        self.assertEqual(self.member.login, 'a_b')

    def test_03_protected_accounts_refused(self):
        root = self.env.ref('base.user_root')
        with self.assertRaises(UserError):
            root.with_user(self.owner).nc_update_profile(login='renamed_root')

    def test_04_member_cannot_edit_anyone(self):
        with self.assertRaises(AccessError):
            self.other.with_user(self.member).nc_update_profile(name='x')
        with self.assertRaises(AccessError):
            self.other.with_user(self.member).action_nc_open_edit()
        with self.assertRaises(AccessError):
            self.member.with_user(self.member).nc_set_profiles(self.contacts.ids)

    def test_05_removing_access_takes_it_away(self):
        self.member.with_user(self.owner).nc_set_profiles(self.contacts.ids)
        wizard = self._dialog(self.member)
        wizard.write({'profile_ids': [(5, 0, 0)]})
        wizard.action_apply()
        self.member.invalidate_recordset()
        self.assertFalse(self.member.has_group('base.group_partner_manager'))

    def test_06_invite_with_several_profiles(self):
        role = self.env['ncollection.role'].search([('kind', '=', 'standard')]).filtered('available')[:1]
        invite = self.env['ncollection.user.invite'].with_user(self.owner).create({
            'name': 'New Person', 'username': 'new.person', 'email': 'n@example.com', 'role_id': role.id,
            'profile_ids': [(6, 0, self.contacts.ids)]})
        invite.action_create_user()
        user = self.env['res.users'].search([('login', '=', 'new.person')])
        user.invalidate_recordset()
        self.assertEqual(user.nc_profile_ids, self.contacts)
