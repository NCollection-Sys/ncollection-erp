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

    def test_a_narrowed_platform_policy_keeps_the_administrator_on_the_curated_page(self):
        """Rule 4: the full form spans business / sales / purchase / inventory, so a platform that narrows one of
        them sends the administrator to the curated page AND the full form refuses their save at the ORM."""
        import json
        from odoo.exceptions import UserError
        from ..models.settings_policy import SECTION_KEYS
        config = self.env['ncollection.workspace.config'].sudo().search([], limit=1) \
            or self.env['ncollection.workspace.config'].sudo().create({})
        levels = {key: 'administer' for key in SECTION_KEYS}
        levels['business'] = 'view'
        config.settings_policy = json.dumps(levels)
        action = self.env['ncollection.business.settings'].with_user(self.owner).nc_settings_entry_action()
        self.assertEqual(action['res_model'], 'ncollection.business.settings')
        with self.assertRaises(UserError):
            self.env['res.config.settings'].with_user(self.owner).create({'group_uom': True})

    def test_the_menu_server_action_runs_for_owner_and_delegate(self):
        """The real path: the web client runs the root menu's server action as the user."""
        server_action = self.env.ref('ncollection_core.action_nc_settings_entry')
        clerk = new_test_user(self.env, login='entry_clerk2', groups='base.group_user')
        owner_result = server_action.with_user(self.owner).with_context(active_model=None).run()
        clerk_result = server_action.with_user(clerk).with_context(active_model=None).run()
        self.assertEqual(owner_result['res_model'], 'res.config.settings')
        self.assertEqual(clerk_result['res_model'], 'ncollection.business.settings')

    def test_somebody_with_one_small_section_lands_on_a_page_they_may_open(self):
        server_action = self.env.ref('ncollection_core.action_nc_settings_entry')
        sections = ('appearance', 'accounting_defaults', 'interface_text', 'document_layout', 'company')
        for index, group in enumerate(sections):
            user = new_test_user(self.env, login='entry_small%s' % index,
                                 groups='base.group_user,ncollection_core.group_settings_%s' % group)
            result = server_action.with_user(user).with_context(active_model=None).run()
            model = self.env[result['res_model']].with_user(user)
            self.assertNotEqual(result['res_model'], 'ncollection.business.settings', group)
            self.assertTrue(model.has_access('read'), "%s: %s" % (group, result['res_model']))
            model.get_views([(False, result['view_mode'].split(',')[0])])
