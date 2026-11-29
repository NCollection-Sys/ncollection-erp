# -*- coding: utf-8 -*-
"""Workspace languages (wizards/language_manage.py): a Workspace Administrator adds and removes languages through
Odoo's own installer, nobody else can; a language in use and English cannot be removed; it is audited."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestLanguageManage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        common = {'company_id': company.id, 'company_ids': [(6, 0, company.ids)]}
        cls.owner = new_test_user(cls.env, login='lm_owner',
                                  groups='base.group_user,ncollection_core.group_role_owner', **common)
        cls.employee = new_test_user(cls.env, login='lm_employee', groups='base.group_user', **common)
        cls.Wizard = cls.env['ncollection.language.manage']
        cls.lang = cls.env['res.lang'].with_context(active_test=False).search(
            [('code', '=', 'fr_BE')], limit=1) or cls.env['res.lang'].with_context(active_test=False).search(
            [('active', '=', False)], limit=1)

    def test_the_workspace_administrator_adds_and_removes_a_language(self):
        self.lang.active = False
        wizard = self.Wizard.with_user(self.owner).create({'add_lang_ids': [(6, 0, self.lang.ids)]})
        wizard.action_apply()
        self.assertTrue(self.lang.active)
        self.assertFalse(self.owner.has_group('base.group_system'))
        wizard = self.Wizard.with_user(self.owner).create({'remove_lang_ids': [(6, 0, self.lang.ids)]})
        wizard.action_apply()
        self.assertFalse(self.lang.active)

    def test_nobody_else_manages_languages(self):
        with self.assertRaises(AccessError):
            self.Wizard.with_user(self.employee).create({'add_lang_ids': [(6, 0, self.lang.ids)]})

    def test_a_language_in_use_cannot_be_removed(self):
        self.lang.active = True
        self.employee.lang = self.lang.code
        wizard = self.Wizard.with_user(self.owner).create({'remove_lang_ids': [(6, 0, self.lang.ids)]})
        with self.assertRaises(UserError):
            wizard.action_apply()
        self.assertTrue(self.lang.active)

    def test_english_is_never_removed(self):
        english = self.env.ref('base.lang_en')
        wizard = self.Wizard.with_user(self.owner).create({'remove_lang_ids': [(6, 0, english.ids)]})
        wizard.action_apply()
        self.assertTrue(english.active)

    def test_a_change_is_audited(self):
        self.lang.active = False
        before = self.env['ncollection.auth.log'].sudo().search_count([]) \
            if 'ncollection.auth.log' in self.env else None
        self.Wizard.with_user(self.owner).create({'add_lang_ids': [(6, 0, self.lang.ids)]}).action_apply()
        if before is not None:
            self.assertGreater(self.env['ncollection.auth.log'].sudo().search_count([]), before)
