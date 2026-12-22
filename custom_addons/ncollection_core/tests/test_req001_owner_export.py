# -*- coding: utf-8 -*-
"""REQ-001: a tenant Owner signing in directly can Export, as the Enter Company proxy could.

Root cause: Export (list_controller.js ``isExportEnable``) needs ``base.group_allow_export`` or ``base.group_system``.
The Enter Company proxy holds ``base.group_system``; the Owner (Option A) holds neither, so Export was missing from
every Actions menu on a direct login. The fix links ``base.group_allow_export`` to the Owner (hooks.ROLE_IMPLICATIONS).
These tests prove the right reaches the ORM, stays bounded by company record rules, and is still refused to a
narrower role.
"""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestReq001OwnerExport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'REQ001 Other Company'})
        cls.owner = new_test_user(cls.env, login='req001owner',
                                  groups='base.group_user,ncollection_core.group_role_owner',
                                  company_id=cls.company_a.id, company_ids=[(6, 0, [cls.company_a.id])])
        cls.employee = new_test_user(cls.env, login='req001emp',
                                     groups='base.group_user,ncollection_core.group_role_employee')
        Partner = cls.env['res.partner']
        cls.mine = Partner.create({'name': 'REQ001 Own A', 'email': 'a@example.test', 'company_id': cls.company_a.id})
        cls.mine2 = Partner.create({'name': 'REQ001 Own B', 'company_id': cls.company_a.id})
        cls.foreign = Partner.create({'name': 'REQ001 Foreign', 'company_id': cls.company_b.id})

    def test_owner_holds_export_but_not_system(self):
        self.assertTrue(self.owner.has_group('base.group_allow_export'))
        self.assertFalse(self.owner.has_group('base.group_system'), 'Option A: still no technical administration')
        self.assertFalse(self.owner.has_group('base.group_erp_manager'))

    def test_owner_exports_one_and_many_records(self):
        Partner = self.env['res.partner'].with_user(self.owner)
        one = Partner.browse(self.mine.id).export_data(['name', 'email'])['datas']
        self.assertEqual(one, [['REQ001 Own A', 'a@example.test']])
        many = Partner.browse((self.mine | self.mine2).ids).export_data(['name'])['datas']
        self.assertEqual(sorted(r[0] for r in many), ['REQ001 Own A', 'REQ001 Own B'])

    def test_export_cannot_read_another_company(self):
        with self.assertRaises(AccessError):
            self.env['res.partner'].with_user(self.owner).browse(self.foreign.id).export_data(['name'])

    def test_narrower_role_is_still_refused(self):
        self.assertFalse(self.employee.has_group('base.group_allow_export'))
        with self.assertRaises(AccessError):
            self.env['res.partner'].with_user(self.employee).browse(self.mine.id).export_data(['name'])

    def test_an_additional_owner_creates_products(self):
        """The right Odoo gives to uid 2 only: every Owner has it, nobody below the Owner gains it."""
        if 'product.template' not in self.env:
            self.skipTest('Products is not installed')
        owner = new_test_user(self.env, login='req001_owner_b',
                              groups='base.group_user,ncollection_core.group_role_owner')
        self.assertFalse(owner.has_group('base.group_system'))
        product = self.env['product.template'].with_user(owner).create({'name': 'REQ001 Synthetic Item'})
        product.write({'list_price': 5.0})
        for role in ('manager', 'ceo', 'sales', 'employee'):
            user = new_test_user(self.env, login='req001_%s_b' % role,
                                 groups='base.group_user,ncollection_core.group_role_%s' % role)
            with self.subTest(role=role):
                self.assertFalse(user.has_group('product.group_product_manager'))
