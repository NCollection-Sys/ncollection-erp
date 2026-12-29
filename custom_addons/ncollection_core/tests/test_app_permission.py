# -*- coding: utf-8 -*-
"""Application Permissions: the defaults stay as they are; a level is given per person, by an administrator only."""
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

ADMINISTRATION = ('sales_team.group_sale_manager', 'account.group_account_manager', 'hr.group_hr_manager',
                  'point_of_sale.group_pos_manager', 'helpdesk_mgmt.group_helpdesk_manager',
                  'payroll.group_payroll_manager')


@tagged('post_install', '-at_install', 'nc_app_permission')
class TestAppPermission(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ncollection.permission.profile']._nc_discover(force=True)
        cls.owner = new_test_user(cls.env, 'app_owner', groups='ncollection_core.group_role_owner')
        cls.second = new_test_user(cls.env, 'app_second_owner', groups='ncollection_core.group_role_owner')
        cls.clerk = new_test_user(cls.env, 'app_clerk', groups='base.group_user')
        cls.levels = cls.env['ncollection.permission.profile'].search([('discovered', '=', True)])

    def _rows(self, user):
        action = self.env['ncollection.app.permission'].with_user(self.owner).action_nc_open()
        return self.env['ncollection.app.permission'].with_user(self.owner).search(
            action['domain'] + [('user_id', '=', user.id)])

    def _missing_level(self, user):
        """A level of any application this person does not hold."""
        level = self.levels.filtered(lambda p: p.source_group_id not in user.all_group_ids)[:1]
        if not level:
            self.skipTest('every level is held')
        return level, self._rows(user).filtered(lambda row: level in row.level_ids)

    def test_every_owner_administers_every_application(self):
        """Owner decision 2026-12-29: a second Owner as well, not only the workspace's first account."""
        for xmlid in ADMINISTRATION:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if group:
                self.assertIn(group, self.second.all_group_ids, xmlid)
                self.assertNotIn(group, self.clerk.all_group_ids, xmlid)

    def test_give_and_take_back(self):
        before = self.clerk.group_ids
        level, row = self._missing_level(self.clerk)
        row.profile_id = level
        self.assertIn(level.source_group_id, self.clerk.all_group_ids)
        self.assertTrue(row.has_level)
        self.assertEqual(row.source, 'Given here')
        self.assertEqual(row.profile_id, level)
        self.assertNotIn(self.env.ref('base.group_system'), self.clerk.all_group_ids)
        row.profile_id = False
        self.assertEqual(self.clerk.group_ids, before, "exactly what was given is taken back")

    def test_give_lower_and_clear_where_a_standard_role_has_the_same_groups(self):
        """Giving an Administrator level completes the groups of a standard role: it must still go away."""
        tried = 0
        for user_xmlid, admin_xmlid in (('point_of_sale.group_pos_user', 'point_of_sale.group_pos_manager'),
                                        ('sales_team.group_sale_salesman', 'sales_team.group_sale_manager'),
                                        ('hr.group_hr_user', 'hr.group_hr_manager')):
            low, high = (self.env.ref(x, raise_if_not_found=False) for x in (user_xmlid, admin_xmlid))
            if not low or not high:
                continue
            for person in (self.second, self.clerk):
                before = person.all_group_ids
                if high in before:
                    continue
                tried += 1
                with self.subTest(person=person.login, level=admin_xmlid):
                    levels = {g: self.levels.filtered(lambda p, g=g: p.source_group_id == g) for g in (low, high)}
                    row = self._rows(person).filtered(lambda r, one=levels[high]: one in r.level_ids)
                    row.profile_id = levels[high]
                    self.assertIn(high, person.all_group_ids)
                    if low not in before:
                        row.profile_id = levels[low]
                        self.assertIn(low, person.all_group_ids)
                        self.assertNotIn(high, person.all_group_ids)
                    row.profile_id = False
                    self.assertEqual(person.all_group_ids, before)
                    if low not in before:
                        # and the other way round: raised, then cleared, leaves nothing behind
                        row.profile_id = levels[low]
                        row.profile_id = levels[high]
                        self.assertIn(high, person.all_group_ids)
                        row.profile_id = False
                        self.assertEqual(person.all_group_ids, before)
                        self.assertFalse(row.level and row.source == 'Held directly', row.source)
        if not tried:
            self.skipTest('no application with two levels here')

    def test_a_role_and_a_level_leave_nothing_behind(self):
        """A standard role covered by a given level, and two custom roles with one group: whatever the order, what was
        given is what is taken back."""
        low = self.env.ref('sales_team.group_sale_salesman_all_leads', raise_if_not_found=False)
        high = self.env.ref('sales_team.group_sale_manager', raise_if_not_found=False)
        if not low or not high:
            self.skipTest('Sales is not installed')
        before = self.clerk.all_group_ids
        Role = self.env['ncollection.role'].with_user(self.owner)
        first, second = [Role.create({'name': name, 'custom_group_ids': [(6, 0, low.ids)]})
                         for name in ('One T', 'Two T')]
        given = self.levels.filtered(lambda p: p.source_group_id == high)
        clerk = self.clerk.with_user(self.owner)
        own = self.clerk.nc_role_ids
        clerk.nc_set_roles((own | first).ids)
        clerk.nc_set_roles((own | first | second).ids)
        clerk.nc_set_roles((own | second).ids)                      # the second role now answers for the group
        self.assertIn(low, self.clerk.all_group_ids)
        clerk.nc_set_profiles(given.ids)
        clerk.nc_set_roles((own | given.sudo()._nc_own_role()).ids)
        self.assertIn(high, self.clerk.all_group_ids)
        clerk.nc_set_profiles([])
        self.assertEqual(self.clerk.all_group_ids, before)

    def test_a_level_given_on_top_of_a_role_takes_over_and_goes_with_its_right(self):
        """Role, then the level of the same group, role removed (the level keeps the right), level cleared: gone."""
        Role = self.env['ncollection.role'].sudo()
        tried = 0
        for level in self.levels:
            group = level.source_group_id
            role = Role.search([('kind', '=', 'standard')]).filtered(
                lambda r: group in r.group_ids and r.available and not r.grants_administration)[:1]
            if not role or group in self.clerk.all_group_ids:
                continue
            tried += 1
            before = self.clerk.all_group_ids
            clerk = self.clerk.with_user(self.owner)
            own = self.clerk.nc_role_ids
            clerk.nc_set_roles((own | role).ids)
            clerk.nc_set_profiles(level.ids)
            clerk.nc_set_roles((own | level.sudo()._nc_own_role()).ids)
            self.assertIn(group, self.clerk.all_group_ids, 'the level still gives it')
            clerk.nc_set_profiles([])
            self.assertEqual(self.clerk.all_group_ids, before, level.name)
        if not tried:
            self.skipTest('no application level that is also a standard role here')

    def test_a_role_and_the_level_of_its_group_given_in_one_save(self):
        """Both are recorded: clearing the level keeps the role, clearing the role as well leaves nothing."""
        Role = self.env['ncollection.role'].sudo()
        tried = 0
        for level in self.levels:
            group = level.source_group_id
            role = Role.search([('kind', '=', 'standard')]).filtered(
                lambda r: group in r.group_ids and r.available and not r.grants_administration)[:1]
            if not role or group in self.clerk.all_group_ids:
                continue
            tried += 1
            before, own = self.clerk.all_group_ids, self.clerk.nc_role_ids
            clerk = self.clerk.with_user(self.owner)
            clerk.nc_set_roles((own | role | level.sudo()._nc_own_role()).ids)
            clerk.nc_set_profiles([])
            self.assertTrue(role.group_ids <= self.clerk.all_group_ids, 'the role given explicitly stays')
            clerk.nc_set_roles(own.ids)
            self.assertEqual(self.clerk.all_group_ids, before, level.name)
        if not tried:
            self.skipTest('no application level that is also a standard role here')

    def test_every_standard_role_given_and_cleared_leaves_nothing(self):
        """Also the two that are the same rights under two names (CRM Manager, Sales Manager)."""
        clerk, own = self.clerk.with_user(self.owner), self.clerk.nc_role_ids
        before = self.clerk.all_group_ids
        for role in self.env['ncollection.role'].sudo().search([('kind', '=', 'standard')]):
            if role in own or not role.available or role.grants_administration:
                continue
            clerk.nc_set_roles((own | role).ids)
            clerk.nc_set_roles(own.ids)
            self.assertEqual(self.clerk.all_group_ids, before, role.code)

    def test_other_applications_and_roles_are_kept(self):
        level, row = self._missing_level(self.clerk)
        row.profile_id = level
        other = self.levels.filtered(lambda p: p.source_group_id.privilege_id != level.source_group_id.privilege_id
                                     and p.source_group_id not in self.clerk.all_group_ids)[:1]
        if not other:
            self.skipTest('one application only')
        self._rows(self.clerk).filtered(lambda r: other in r.level_ids).profile_id = other
        self.assertEqual(self.clerk.nc_profile_ids, level | other)

    def test_a_level_already_held_through_a_role_is_refused(self):
        held = self.levels.filtered(lambda p: p.source_group_id in self.second.all_group_ids)[:1]
        if not held:
            self.skipTest('the Owner role brings no application level here')
        row = self._rows(self.second).filtered(lambda r: held in r.level_ids)
        self.assertIn('Role', row.source)
        with self.assertRaises(UserError):
            row.profile_id = held

    def test_one_row_per_application(self):
        """Sales and Point of Sale share a category in Odoo: two applications, two rows, both can be given.

        Two synthetic applications in one category stand for them, so the case runs where Point of Sale is absent."""
        category = self.env['ir.module.category'].create({'name': 'Shared category T'})
        pairs = [self.env['res.groups'].create({
            'name': 'Level', 'privilege_id': self.env['res.groups.privilege'].create({
                'name': 'Application %s' % name, 'category_id': category.id}).id}) for name in ('A', 'B')]
        self.env['ncollection.permission.profile']._nc_discover(force=True)
        levels = self.env['ncollection.permission.profile'].search([('discovered', '=', True)])
        rows = self._rows(self.clerk)
        self.assertEqual(len(rows), len(rows.mapped('application')), rows.mapped('application'))
        for row in rows:
            self.assertEqual(len(row.level_ids.source_group_id.privilege_id), 1)
        groups = [self.env.ref(x, raise_if_not_found=False)
                  for x in ('sales_team.group_sale_manager', 'point_of_sale.group_pos_manager')]
        if all(groups):
            pairs += groups
        for group in pairs:
            level = levels.filtered(lambda p, g=group: p.source_group_id == g)
            rows.filtered(lambda r, one=level: one in r.level_ids).profile_id = level
        for group in pairs:
            self.assertIn(group, self.clerk.all_group_ids)

    def test_only_an_administrator(self):
        with self.assertRaises(AccessError):
            self.env['ncollection.app.permission'].with_user(self.clerk).action_nc_open()
        level, row = self._missing_level(self.clerk)
        with self.assertRaises(AccessError):
            row.with_user(self.clerk).write({'profile_id': level.id})
        with self.assertRaises(UserError):
            row.write({'user_id': self.clerk.id})
        service = new_test_user(self.env, 'robot@ncollection.internal', groups='base.group_user')
        with self.assertRaises(UserError):
            service.with_user(self.owner).nc_set_profiles(level.ids)

    def test_a_level_of_another_application_is_refused(self):
        level, row = self._missing_level(self.clerk)
        mine = level.source_group_id.privilege_id
        foreign = self.levels.filtered(lambda p: p.source_group_id.privilege_id != mine)[:1]
        if foreign:
            with self.assertRaises(ValidationError):
                row.profile_id = foreign

    def test_standard_roles_for_point_of_sale_and_helpdesk(self):
        for code, xmlid in (('pos_manager', 'point_of_sale.group_pos_manager'),
                            ('helpdesk_manager', 'helpdesk_mgmt.group_helpdesk_manager')):
            role = self.env['ncollection.role'].search([('code', '=', code)])
            self.assertEqual(len(role), 1)
            self.assertFalse(role.grants_administration)
            self.assertEqual(role.available, bool(self.env.ref(xmlid, raise_if_not_found=False)))
