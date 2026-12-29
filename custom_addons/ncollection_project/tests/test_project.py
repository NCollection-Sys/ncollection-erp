# -*- coding: utf-8 -*-
from datetime import datetime

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestNcProject(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.worker = new_test_user(
            cls.env, 'nc_ts_worker', groups='base.group_user,hr_timesheet.group_hr_timesheet_user')
        cls.approver = new_test_user(
            cls.env, 'nc_ts_approver',
            groups='base.group_user,project.group_project_user,hr_timesheet.group_hr_timesheet_approver')
        cls.manager = new_test_user(cls.env, 'nc_pm', groups='base.group_user,project.group_project_manager')
        cls.employee = cls.env['hr.employee'].create(
            {'name': 'Worker', 'user_id': cls.worker.id, 'hourly_cost': 50.0})
        cls.project = cls.env['project.project'].create(
            {'name': 'Showroom', 'allow_timesheets': True, 'privacy_visibility': 'employees'})
        cls.task = cls.env['project.task'].create({'name': 'Survey', 'project_id': cls.project.id})
        cls.line = cls.env['account.analytic.line'].with_user(cls.worker).create({
            'name': 'On site', 'project_id': cls.project.id, 'task_id': cls.task.id, 'unit_amount': 3.0})

    # ---- schedule
    def test_every_list_of_tasks_with_a_calendar_offers_the_schedule(self):
        for xmlid in ('project.act_project_project_2_project_task_all', 'project.action_view_my_task',
                      'project.action_view_all_task', 'ncollection_project.action_schedule'):
            action = self.env.ref(xmlid)
            modes = [mode for _view, mode in action.views]
            self.assertEqual(modes.count('nc_gantt'), 1, xmlid)
        self.assertEqual(self.env.ref('ncollection_project.action_schedule').views[0][1], 'nc_gantt')
        self.assertNotIn('nc_gantt', [m for _v, m in self.env.ref('project.open_view_project_all').views])

    def test_the_schedule_view_is_served_with_its_fields(self):
        views = self.env['project.task'].with_user(self.manager).get_views([(False, 'nc_gantt')])
        self.assertIn('date_start="planned_date_begin"', views['views']['nc_gantt']['arch'])
        self.assertLessEqual({'planned_date_begin', 'date_deadline', 'user_ids', 'allocated_hours'},
                             set(views['models']['project.task']['fields']))

    def test_a_gantt_view_that_names_an_unknown_field_is_refused(self):
        for arch in ('<nc_gantt date_start="nope" date_stop="date_deadline"/>',
                     '<nc_gantt date_start="planned_date_begin"/>'):
            with self.assertRaises(ValidationError):
                self.env['ir.ui.view'].create({'name': 'x', 'model': 'project.task', 'type': 'nc_gantt', 'arch': arch})

    def test_a_task_cannot_start_after_its_deadline(self):
        self.task.write({'planned_date_begin': datetime(2026, 5, 1, 8), 'date_deadline': datetime(2026, 5, 3, 16)})
        with self.assertRaises(ValidationError):
            self.task.planned_date_begin = datetime(2026, 5, 4, 8)

    # ---- validation of hours
    def test_validated_hours_do_not_change_until_they_are_reset(self):
        self.line.with_user(self.approver).action_nc_validate()
        self.assertTrue(self.line.nc_validated)
        self.assertEqual(self.line.nc_validated_by, self.approver)
        self.assertTrue(self.line.with_user(self.worker).readonly_timesheet)
        for user in (self.worker, self.approver):
            with self.assertRaises(UserError):
                self.line.with_user(user).unit_amount = 9.0
            with self.assertRaises(UserError):
                self.line.with_user(user).unlink()
        self.line.with_user(self.approver).action_nc_reset_validation()
        self.line.with_user(self.worker).unit_amount = 4.0
        self.assertEqual(self.line.unit_amount, 4.0)
        self.assertFalse(self.line.nc_validated_by)

    def test_only_an_approver_validates_and_nobody_writes_the_flag(self):
        line = self.line.with_user(self.worker)
        with self.assertRaises(AccessError):
            line.action_nc_validate()
        for user in (self.worker, self.approver):
            with self.assertRaises(AccessError):
                self.line.with_user(user).write({'nc_validated': True})
        with self.assertRaises(AccessError):
            self.env['account.analytic.line'].with_user(self.worker).create({
                'name': 'x', 'project_id': self.project.id, 'unit_amount': 1.0, 'nc_validated': True})
        self.assertFalse(self.line.nc_validated)

    def test_other_analytic_lines_are_left_alone(self):
        plan = self.env['account.analytic.plan'].create({'name': 'P'})
        account = self.env['account.analytic.account'].create({'name': 'A', 'plan_id': plan.id})
        line = self.env['account.analytic.line'].create({'name': 'cost', plan._column_name(): account.id,
                                                         'amount': -5.0})
        line.with_user(self.approver).sudo().action_nc_validate()
        self.assertFalse(line.nc_validated)
        line.name = 'renamed'

    # ---- margins
    def test_margins_are_the_figures_of_odoos_project_dashboard(self):
        project = self.project.with_user(self.manager)
        items = project._get_profitability_items(False)
        cost = items['costs']['total']['billed']
        self.assertLess(cost, 0.0, 'three hours at 50 are a cost')
        self.assertAlmostEqual(project.nc_cost, cost)
        self.assertAlmostEqual(project.nc_margin, items['revenues']['total']['invoiced'] + cost)
        self.assertAlmostEqual(
            project.nc_forecast_margin,
            sum(items['revenues']['total'].values()) + sum(items['costs']['total'].values()))

    def test_margins_are_for_project_managers(self):
        self.assertEqual(self.project.with_user(self.approver).nc_cost, 0.0)
        for name in ('menu_project_margins', 'menu_project_forecast_margins'):
            menu = self.env.ref('ncollection_project.' + name)
            self.assertEqual(menu.group_ids, self.env.ref('project.group_project_manager'))

    def test_the_analysis_report_can_filter_on_validation(self):
        """The timesheet search is the parent of the report's own search: a filter there needs its field here."""
        report = self.env['timesheets.analysis.report']
        self.assertIn('nc_validated', report._fields)
        views = self.env['ir.ui.view'].search([('model', '=', report._name), ('type', '=', 'search')])
        self.assertTrue(views)
        for view in views.filtered(lambda v: v.mode == 'primary'):
            arch = report.get_view(view.id, 'search')['arch']
            self.assertIn('nc_to_validate', arch, view.display_name)
        report.search_count([('nc_validated', '=', False)])
