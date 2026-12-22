# -*- coding: utf-8 -*-
"""REQ-005: one General Settings entry; the complete settings form carries the six Company functions."""
from lxml import etree

from odoo.tests import TransactionCase, new_test_user, tagged

COMPANY_BUTTONS = (
    'ncollection_core.action_workspace_company',                # (1) Edit Company
    'web.action_base_document_layout_configurator',             # (2) Document Layout
    'ncollection_core.action_workspace_appearance',             # (3) Appearance
    'ncollection_branding.action_print_settings',               # (4) Print Settings
    'ncollection_branding.action_document_stamp',               # (5) Document Stamps
    'ncollection_core.action_label_override',                   # (6) Interface Text: Manage Labels
    'ncollection_core.action_label_rule',                       # (6) and Terminology
)


@tagged('post_install', '-at_install')
class TestReq005UnifiedSettings(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = new_test_user(cls.env, login='req005owner',
                                  groups='base.group_user,ncollection_core.group_role_owner')
        cls.employee = new_test_user(cls.env, login='req005emp',
                                     groups='base.group_user,ncollection_core.group_role_employee')

    def test_one_settings_entry_and_old_link_kept(self):
        self.assertFalse(self.env.ref('ncollection_core.menu_nc_all_app_settings', raise_if_not_found=False),
                         'no competing "All App Settings" menu')
        general = self.env.ref('ncollection_core.menu_workspace_business_settings')
        self.assertEqual(general.action, self.env.ref('ncollection_core.action_nc_settings_entry'))
        self.assertTrue(self.env.ref('ncollection_core.action_nc_all_app_settings', raise_if_not_found=False),
                        'old deep links still resolve')

    def test_owner_opens_the_complete_form_with_all_six_company_functions(self):
        action = self.env['ncollection.business.settings'].with_user(self.owner).nc_settings_entry_action()
        self.assertEqual(action['res_model'], 'res.config.settings')
        view = self.env['res.config.settings'].with_user(self.owner).get_view(view_type='form')
        arch = etree.fromstring(view['arch'])
        buttons = {b.get('name') for b in arch.iter('button')}
        for xmlid in COMPANY_BUTTONS:
            ref = self.env.ref(xmlid, raise_if_not_found=False)
            if ref:
                self.assertIn(str(ref.id), buttons, '%s missing from General Settings' % xmlid)
        self.assertTrue(arch.xpath("//block[@name='nc_company']"))
        self.assertTrue(arch.xpath("//block[@name='nc_access']"))
        settings = self.env['res.config.settings'].with_user(self.owner).create({})
        self.assertIn(settings.nc_level_company, ('edit', 'administer', 'view'))

    def test_owner_edits_own_company_identity_without_platform_rights(self):
        company = self.env.company
        company.with_user(self.owner).write({'name': 'REQ005 Legal Name LLC'})
        self.assertEqual(company.name, 'REQ005 Legal Name LLC')
        self.assertFalse(self.owner.has_group('base.group_system'))

    def test_narrow_user_does_not_get_the_complete_form(self):
        action = self.env['ncollection.business.settings'].with_user(self.employee).nc_settings_entry_action()
        self.assertEqual(action['res_model'], 'ncollection.business.settings')
