# -*- coding: utf-8 -*-
from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import G, M, ROLES, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestSecurity(ConstructionCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contract = cls._make_contract([('A', 100, 100, 70)])
        cls.other = cls._make_project('Hidden project', nc_member_ids=[Command.clear()],
                                      user_id=cls.users['manager'].id)
        cls.hidden = cls.env[M % 'contract'].create({
            'title': 'Hidden', 'project_id': cls.other.id, 'partner_id': cls.owner.id,
            'currency_id': cls.company.currency_id.id})
        cls.env[M % 'boq'].create({'contract_id': cls.hidden.id, 'name': 'Hidden BOQ'})
        cls.plain = new_test_user(cls.env, login='nc_constr_none', groups='base.group_user', company_id=cls.company.id,
                                  company_ids=[Command.set(cls.company.ids)])

    def test_no_role_no_access(self):
        for model in self.env:
            if model.startswith('ncollection.construction.') and not self.env[model]._abstract:
                self.assertFalse(self.env[model].with_user(self.plain).has_access('read'), model)
        admin = new_test_user(self.env, login='nc_constr_settings', groups='base.group_system',
                              company_id=self.company.id)
        self.assertFalse(admin.has_group(G % 'reader'), 'an administrator of the system is given no Construction role')
        self.assertNotIn(self.env.ref('ncollection_construction.menu_root').id,
                         self.env['ir.ui.menu'].with_user(self.plain)._visible_menu_ids())

    def test_membership(self):
        for role in ROLES:
            Contract = self.env[M % 'contract'].with_user(self.users[role])
            sees_all = self.users[role].has_group(G % 'all_projects')
            self.assertEqual(bool(Contract.search([('id', '=', self.hidden.id)])), sees_all, role)
            Project = self.env['project.project'].with_user(self.users[role])
            self.assertEqual(bool(Project.search([('id', '=', self.other.id)])), sees_all, role)
            self.assertTrue(Contract.search([('id', '=', self.contract.id)]), role)
            if not sees_all:
                with self.assertRaises(AccessError):
                    self.hidden.with_user(self.users[role]).read(['title'])
                Boq = self.env[M % 'boq'].with_user(self.users[role])
                self.assertFalse(Boq.search([('id', 'in', self.hidden.sudo().boq_ids.ids)]), role)
        Contract = self.env[M % 'contract'].with_user(self.users['reader'])
        self.assertEqual(Contract._read_group([], aggregates=['__count'])[0][0], 1)

    def test_companies(self):
        other = self.env['res.company'].create({'name': 'NC Second Contracting'})
        boss = new_test_user(self.env, login='nc_constr_two', groups='base.group_user,%s' % (G % 'manager'),
                             company_id=other.id,
                             company_ids=[Command.set(other.ids)])
        self.assertFalse(self.env[M % 'contract'].with_user(boss).search([]))
        with self.assertRaises(AccessError):
            self.contract.with_user(boss).read(['title'])
        boss.company_ids += self.company
        both = self.env[M % 'contract'].with_user(boss)
        self.assertFalse(both.with_context(allowed_company_ids=other.ids).search([]))
        self.assertTrue(both.with_context(allowed_company_ids=(other + self.company).ids).search([]))

    def test_money_is_hidden_by_field(self):
        line, item = self.contract.boq_id.line_ids, self.contract.sudo().item_ids
        engineer, surveyor, buyer = (self.users[r] for r in ('site_engineer', 'surveyor', 'procurement'))
        for record, name in ((line, 'unit_price'), (line, 'unit_cost'), (self.contract, 'original_amount'),
                             (item, 'unit_price')):
            with self.assertRaises(AccessError, msg=name):
                record.with_user(engineer).read([name])
            with self.assertRaises(AccessError, msg=name):
                record.with_user(buyer).export_data([name])
            with self.assertRaises(AccessError, msg=name):
                record.with_user(engineer).search([(name, '>', 1)])
        self.assertEqual(line.with_user(surveyor).read(['unit_price'])[0]['unit_price'], 100)
        self.assertFalse(self.env[M % 'budget'].with_user(surveyor).has_access('read'))

    def test_the_server_decides(self):
        """What a person may not send: states, links, numbers, through values or through the context."""
        surveyor = self.users['surveyor']
        for vals in ({'state': 'approved'}, {'original_amount': 5}, {'name': 'X'}):
            with self.assertRaises(UserError):
                self.env[M % 'contract'].with_user(surveyor).create({
                    'title': 'x', 'project_id': self.project.id, 'partner_id': self.owner.id, **vals})
        contract = self.env[M % 'contract'].with_user(surveyor).with_context(
            default_state='approved', default_original_amount=9).create({
                'title': 'x', 'project_id': self.project.id, 'partner_id': self.owner.id,
                'currency_id': self.company.currency_id.id})
        self.assertEqual((contract.state, contract.original_amount), ('draft', 0))
        with self.assertRaises(UserError):
            self.env[M % 'approval.log'].with_user(self.users['admin']).create({'decision': 'approved'})
        with self.assertRaises(UserError):
            self.contract.approval_log_ids.with_user(self.users['admin']).unlink()

    def test_private_methods_and_wizards(self):
        with self.assertRaises(AccessError):
            self.env[M % 'controls'].with_user(self.users['manager']).create({}).action_save()
        self.env[M % 'controls'].with_user(self.users['admin']).create({'overrun': 3}).action_save()
        self.assertEqual(self.company.nc_construction_overrun, 3)
        wizard = self.env[M % 'reject.wizard'].with_user(self.users['reader']).create({
            'res_model': 'res.partner', 'res_ids': str(self.owner.id), 'note': 'x'})
        with self.assertRaises(UserError):
            wizard.action_reject()
        wizard = self.env[M % 'reject.wizard'].with_user(self.users['reader']).create({
            'res_model': M % 'contract', 'res_ids': str(self.hidden.id), 'note': 'x'})
        with self.assertRaises(AccessError):
            wizard.action_reject()

    def test_every_role_opens_its_screens(self):
        """The views of each menu load, and their lists read, for whoever sees that menu."""
        for role in ROLES:
            env = self.env(user=self.users[role].id)
            root = self.env.ref('ncollection_construction.menu_root')
            visible = env['ir.ui.menu'].browse(env['ir.ui.menu']._visible_menu_ids())
            menus = visible.filtered(lambda m: str(root.id) in (m.parent_path or '').split('/') and m.action)
            self.assertGreater(len(menus), 5, role)
            for action in menus.mapped('action'):
                if action._name != 'ir.actions.act_window':
                    continue
                views = action.sudo()._get_action_dict()['views']
                got = env[action.res_model].get_views([(i, 'list' if t == 'tree' else t) for i, t in views])['views']
                for kind in ('list', 'form'):
                    if kind in got:
                        self.assertTrue(got[kind]['arch'])
                names = [n
                         for n in env[action.res_model].get_views([(i, t) for i,
                                                                   t in views])['models'][action.res_model]['fields']]
                env[action.res_model].search([], limit=3).read(names)
