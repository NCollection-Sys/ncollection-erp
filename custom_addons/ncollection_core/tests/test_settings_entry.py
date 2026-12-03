# -*- coding: utf-8 -*-
"""The Settings app opens a Workspace Administrator on Odoo's OWN settings form (every installed application's
complete settings, guarded save), never on the curated page whose app tabs were a subset; a delegate keeps the page
of their delegated sections."""
from lxml import etree

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestSettingsEntry(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from ..hooks import _sync_role_implications
        _sync_role_implications(cls.env)
        cls.owner = new_test_user(cls.env, login='entry_owner',
                                  groups='base.group_user,ncollection_core.group_role_owner')

    def test_the_settings_app_opens_the_complete_form_for_an_administrator(self):
        self.assertTrue(self.owner.has_group('ncollection_core.group_tenant_admin'))
        self.assertFalse(self.owner.has_group('base.group_system'))
        root = self.env.ref('ncollection_core.menu_workspace_settings_root')
        self.assertEqual(root.action, self.env.ref('ncollection_core.action_nc_settings_entry'))
        action = self.env['ncollection.business.settings'].with_user(self.owner).nc_settings_entry_action()
        self.assertEqual(action['res_model'], 'res.config.settings')

    def test_a_delegate_keeps_the_page_of_their_sections(self):
        clerk = new_test_user(self.env, login='entry_clerk', groups='base.group_user')
        action = self.env['ncollection.business.settings'].with_user(clerk).nc_settings_entry_action()
        self.assertEqual(action['res_model'], 'ncollection.business.settings')

    def test_no_curated_subset_of_an_app_for_an_administrator(self):
        arch = self.env['ncollection.business.settings'].with_user(self.owner).get_views(
            [(False, 'form')])['views']['form']['arch']
        apps = {a.get('name') for a in etree.fromstring(arch).iter('app')}
        for subset in ('crm', 'mrp', 'project', 'hr', 'hr_attendance', 'hr_expense', 'point_of_sale', 'mass_mailing'):
            self.assertNotIn(subset, apps, "the administrator's apps are on Odoo's own complete settings form")
