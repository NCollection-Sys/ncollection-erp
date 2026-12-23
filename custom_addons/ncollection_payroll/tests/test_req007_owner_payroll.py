# -*- coding: utf-8 -*-
"""REQ-007: EVERY Owner of a workspace with Payroll reaches Payroll (not only uid 2, which OCA's data favours), as
Officer: without HR administration (owner decision 2026-12-22). No other role gains it from the Owner link.
Synthetic users only; no payslip is computed."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ncollection_payroll.hooks import post_init_hook


@tagged('post_install', '-at_install', 'req007')
class TestReq007OwnerPayroll(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        common = {'company_id': company.id, 'company_ids': [(6, 0, company.ids)]}
        cls.owner2 = new_test_user(cls.env, login='req007_owner2',
                                   groups='base.group_user,ncollection_core.group_role_owner', **common)
        cls.employee = new_test_user(cls.env, login='req007_employee',
                                     groups='base.group_user,ncollection_core.group_role_employee', **common)
        cls.manager = new_test_user(cls.env, login='req007_manager',
                                    groups='base.group_user,ncollection_core.group_role_manager', **common)

    def test_a_second_owner_opens_payroll_without_hr_administration(self):
        self.assertTrue(self.owner2.has_group('payroll.group_payroll_user'))
        for administration in ('payroll.group_payroll_manager', 'hr.group_hr_manager'):
            self.assertFalse(self.owner2.has_group(administration), administration)
        self.env['hr.payslip'].with_user(self.owner2).check_access('read')
        menu = self.env.ref('payroll.payroll_menu_root')
        visible = self.env['ir.ui.menu'].with_user(self.owner2)._visible_menu_ids()
        self.assertIn(menu.id, visible, "the Payroll application is in the Owner's apps")

    def test_installation_leaves_the_first_owner_an_officer(self):
        """OCA's data makes uid 2 (the first Owner) a Manager; our installation takes exactly that back."""
        first, manager = self.env.ref('base.user_admin'), self.env.ref('payroll.group_payroll_manager')
        first.write({'group_ids': [(4, manager.id), (4, self.env.ref('ncollection_core.group_role_owner').id)]})
        given = new_test_user(self.env, login='req007_given', groups='base.group_user,payroll.group_payroll_manager')
        post_init_hook(self.env)
        self.assertFalse(first.has_group('payroll.group_payroll_manager'))
        self.assertTrue(first.has_group('payroll.group_payroll_user'))
        self.assertTrue(given.has_group('payroll.group_payroll_manager'), 'only the automatic grant goes')

    def test_an_owner_gives_and_takes_back_the_manager_level(self):
        """The way to a Payroll Manager after the installation: Settings > Application Permissions."""
        Profile, Permission = self.env['ncollection.permission.profile'], self.env['ncollection.app.permission']
        Profile._nc_discover(force=True)
        manager = self.env.ref('payroll.group_payroll_manager')
        level = Profile.search([('discovered', '=', True), ('source_group_id', '=', manager.id)])
        action = Permission.with_user(self.owner2).action_nc_open()
        for person in (self.owner2, self.employee):
            row = Permission.with_user(self.owner2).search(action['domain'] + [('user_id', '=', person.id)]).filtered(
                lambda one: level in one.level_ids)
            before = person.all_group_ids
            row.profile_id = level
            self.assertIn(manager, person.all_group_ids, person.login)
            row.profile_id = False
            self.assertEqual(person.all_group_ids, before, 'no residual access')

    def test_other_roles_get_no_payroll(self):
        for user in (self.employee, self.manager):
            self.assertFalse(user.has_group('payroll.group_payroll_user'), user.login)
            with self.assertRaises(AccessError):
                self.env['hr.payslip'].with_user(user).check_access('read')
            visible = self.env['ir.ui.menu'].with_user(user)._visible_menu_ids()
            self.assertNotIn(self.env.ref('payroll.payroll_menu_root').id, visible, user.login)

    def test_owner_cannot_write_salary_rule_code(self):
        """safe_eval over live records reaches .env and .sudo(): writing that text is a platform right."""
        attack = "employee.env['res.users'].sudo().browse(1)\nresult = 0"
        self.owner2.group_ids = [(4, self.env.ref('payroll.group_payroll_manager').id)]    # given per person
        Rule = self.env['hr.salary.rule'].with_user(self.owner2)
        category = self.env['hr.salary.rule.category'].search([], limit=1)
        base = {'name': 'Synthetic rule', 'code': 'REQ007X', 'category_id': category.id, 'amount_select': 'fix'}
        rule = Rule.create(dict(base, amount_fix=10.0))
        rule.write({'amount_fix': 25.0, 'name': 'Synthetic rule 2', 'quantity': '2'})
        self.assertEqual(rule.amount_fix, 25.0, 'the data of a rule stays the Owner\'s')
        for name in ('amount_python_compute', 'condition_python', 'condition_range', 'quantity',
                     'amount_percentage_base'):
            with self.subTest(field=name):
                with self.assertRaises(AccessError):
                    rule.write({name: attack})
                with self.assertRaises(AccessError), self.cr.savepoint():
                    Rule.create(dict(base, code='REQ007Y', **{name: attack}))
                with self.assertRaises(AccessError), self.cr.savepoint():
                    Rule.with_context(**{'default_' + name: attack}).create(dict(base, code='REQ007Z'))
        # duplicating an existing rule adds no new code; the platform administrator keeps the native right
        self.env['hr.salary.rule'].create(dict(base, code='REQ007C', amount_select='code',
                                               amount_python_compute='result = contract.wage * 0.123'))
        known = self.env['hr.salary.rule'].search([('code', '=', 'REQ007C')])
        self.assertTrue(known.with_user(self.owner2).copy())
        admin = new_test_user(self.env, login='req007_platform',
                              groups='base.group_user,base.group_system,payroll.group_payroll_manager')
        rule.with_user(admin).write({'amount_python_compute': 'result = 1'})
        self.assertEqual(rule.amount_python_compute, 'result = 1')
