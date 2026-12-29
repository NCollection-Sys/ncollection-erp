# -*- coding: utf-8 -*-
"""R01: a workspace Owner (no base.group_system) gets EVERY setting of every installed app, or a documented reason.

Discovered from Odoo's own combined settings form, so an app installed later is covered without editing this test."""
from odoo.tests import TransactionCase, new_test_user, tagged

OWNER = 'base.group_user,ncollection_core.group_role_owner'
APP_MANAGERS = ['account.group_account_manager', 'sales_team.group_sale_manager', 'hr.group_hr_manager',
                'helpdesk_mgmt.group_helpdesk_manager', 'point_of_sale.group_pos_manager',
                'payroll.group_payroll_manager',               # OCA payroll adds base.user_admin on install
                'hr_attendance.group_hr_attendance_manager',   # so does Odoo's own Attendances
                'project.group_project_manager',               # Odoo's own Project
                'hr_timesheet.group_timesheet_manager']        # and its Timesheets (ncollection_project brings them)


@tagged('post_install', '-at_install')
class TestSettingsCoverage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # what every tenant runs on each registry load: the Owner role implies the installed apps' manager groups
        from ..hooks import _sync_role_implications
        _sync_role_implications(cls.env)
        # a PROVISIONED Owner: the tenant's admin account, which keeps Odoo's own app-manager groups (Option A removes
        # only base.group_system / base.group_erp_manager). The Owner ROLE alone does not imply these - an owner
        # decision recorded in ARCHITECTURE_SECURITY 4.4, not something a coverage test may grant.
        managers = [x for x in APP_MANAGERS if cls.env.ref(x, raise_if_not_found=False)]
        cls.owner = new_test_user(cls.env, login='cov_owner', groups=','.join([OWNER] + managers))
        cls.Coverage = cls.env['ncollection.settings.coverage']

    def test_owner_is_not_system(self):
        self.assertFalse(self.owner.has_group('base.group_system'))

    def test_every_installed_app_is_covered_and_saves(self):
        report = self.Coverage._nc_report(self.owner, save_test=True)
        self.assertTrue(report, "no settings app discovered")
        failures = {row['app']: row['missing'] + row['save_failed'] for row in report if row['status'] != 'PASS'}
        self.assertFalse(failures, "settings an Owner cannot use, without a documented reason: %s" % failures)

    def test_a_restriction_without_reason_is_missing(self):
        verdict, _why = self.Coverage._nc_why(self.owner, {'base.group_no_one'})
        self.assertEqual(verdict, 'justified')
        verdict, why = self.Coverage._nc_why(self.owner, {'base.group_portal'})
        self.assertEqual(verdict, 'missing')
        self.assertIn('base.group_portal', why)

    def test_discovery_reads_the_combined_form(self):
        apps = self.Coverage._nc_settings_of(
            self.env['res.config.settings'].sudo()._get_view(None, 'form')[0])
        self.assertIn('general_settings', apps)

    def test_owner_page_save_round_trip(self):
        # the page's own Save (web_save reads every field back as the user): failed for every CRM tenant's Owner
        self.assertEqual(self.Coverage._nc_page_save(self.owner), '')

    def test_shop_level_module_switches_are_app_switches(self):
        # pos_module_* installs a module (pos.config._check_modules_to_install): refused like module_*
        from ..models.module_settings import is_app_switch
        self.assertTrue(is_app_switch('pos_module_pos_restaurant'))
        self.assertTrue(is_app_switch('module_crm'))
        self.assertFalse(is_app_switch('pos_cash_rounding'))
        if 'pos_module_pos_restaurant' in self.env['res.config.settings']._fields:
            from odoo.exceptions import UserError
            with self.assertRaises(UserError):
                self.env['res.config.settings'].with_user(self.owner).create({'pos_module_pos_restaurant': True})
