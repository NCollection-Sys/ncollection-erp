# -*- coding: utf-8 -*-
"""R14 operation-level matrix on Accounting: Permission Profile -> Role -> User, checked where a crafted request
lands (ORM, JSON-RPC, the export routes, the report URL), never on a hidden button and never as a superuser.

Profiles are created BY THE OWNER (Owner + Tenant Administrator, not base.group_system):
  Accounting - read only   account.group_account_readonly
  Billing                  account.group_account_invoice
  Export                   base.group_allow_export
"""
import json

from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged('post_install', '-at_install', 'nc_r14_ops')
class TestR14OperationMatrix(HttpCase, AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        cls.owner = new_test_user(cls.env, login='r14ops_owner', company_id=company.id, groups=(
            'base.group_user,ncollection_core.group_role_owner,ncollection_core.group_tenant_admin'))
        cls.clerk = new_test_user(cls.env, login='r14ops_clerk', groups='base.group_user', company_id=company.id)
        Profile = cls.env['ncollection.permission.profile'].with_user(cls.owner)
        Role = cls.env['ncollection.role'].with_user(cls.owner)
        acc_cat = cls.env.ref('base.module_category_accounting')
        ro_group = cls.env.ref('account.group_account_readonly')
        bill_group = cls.env.ref('account.group_account_invoice')
        export_group = cls.env.ref('base.group_allow_export')
        cls.p_ro = Profile.create({'name': 'Accounting - read only', 'category_id': acc_cat.id,
                                   'group_ids': [(6, 0, ro_group.ids)]})
        cls.p_bill = Profile.create({'name': 'Billing', 'category_id': acc_cat.id,
                                     'group_ids': [(6, 0, bill_group.ids)]})
        cls.p_export = Profile.create({
            'name': 'Export', 'category_id': cls.env.ref('base.group_partner_manager').privilege_id.category_id.id,
            'group_ids': [(6, 0, export_group.ids)]})
        cls.r_ro = Role.create({'name': 'R14 Auditor', 'profile_ids': [(6, 0, cls.p_ro.ids)]})
        cls.r_bill = Role.create({'name': 'R14 Billing', 'profile_ids': [(6, 0, cls.p_bill.ids)]})
        cls.r_export = Role.create({'name': 'R14 Export', 'profile_ids': [(6, 0, cls.p_export.ids)]})
        cls.invoice = cls.init_invoice('out_invoice', partner=cls.partner_a, amounts=[100.0], post=True)
        cls.draft = cls.init_invoice('out_invoice', partner=cls.partner_a, amounts=[50.0])

    # ------------------------------------------------------------------ helpers
    def _roles(self, *roles):
        ids = [r.id for r in roles]
        self.clerk.with_user(self.owner).nc_set_roles(ids)
        self.env.invalidate_all()

    def _move(self, record=None):
        return (record or self.invoice).with_user(self.clerk)

    def _new_invoice_vals(self):
        return {'move_type': 'out_invoice', 'partner_id': self.partner_a.id,
                'invoice_line_ids': [(0, 0, {'name': 'x', 'quantity': 1, 'price_unit': 10.0})]}

    def _rpc(self, model, method, args, kwargs=None):
        payload = {'jsonrpc': '2.0', 'method': 'call', 'id': 1, 'params': {
            'model': model, 'method': method, 'args': args, 'kwargs': kwargs or {}}}
        res = self.url_open('/web/dataset/call_kw/%s/%s' % (model, method), data=json.dumps(payload),
                            headers={'Content-Type': 'application/json'})
        return res.json()

    def _export(self, route):
        data = {'model': 'account.move', 'fields': [{'name': 'name', 'label': 'Number'}],
                'ids': self.invoice.ids, 'domain': [], 'import_compat': False}
        return self.url_open(route, data={'data': json.dumps(data), 'csrf_token': http.Request.csrf_token(self)})

    # ------------------------------------------------------------------ the matrix
    def test_01_no_role_denied_everything(self):
        self._roles()
        with self.assertRaises(AccessError):
            self._move().read(['name'])
        with self.assertRaises(AccessError):
            self.env['account.move'].with_user(self.clerk).create(self._new_invoice_vals())

    def test_02_read_only_profile(self):
        self._roles(self.r_ro)
        self.assertEqual(self._move().read(['name'])[0]['name'], self.invoice.name)        # read allowed
        with self.assertRaises(AccessError):                                                # create denied
            self.env['account.move'].with_user(self.clerk).create(self._new_invoice_vals())
        with self.assertRaises(AccessError):                                                # write denied
            self._move(self.draft).write({'ref': 'tamper'})
        with self.assertRaises(AccessError):                                                # delete denied
            self._move(self.draft).unlink()
        with self.assertRaises(AccessError):                                                # post denied
            self._move(self.draft).action_post()
        with self.assertRaises(UserError):                                                  # reverse denied
            self.env['account.move.reversal'].with_user(self.clerk).with_context(
                active_model='account.move', active_ids=self.invoice.ids).create(
                {'journal_id': self.invoice.journal_id.id}).refund_moves()
        self.assertEqual(self.invoice.state, 'posted')
        self.assertFalse(self.invoice.reversal_move_ids)

    def test_03_billing_profile_operates(self):
        self._roles(self.r_bill)
        move = self.env['account.move'].with_user(self.clerk).create(self._new_invoice_vals())
        move.write({'ref': 'ok'})
        move.action_post()
        self.assertEqual(move.state, 'posted')
        self.env['account.move.reversal'].with_user(self.clerk).with_context(
            active_model='account.move', active_ids=move.ids).create(
            {'journal_id': move.journal_id.id}).refund_moves()
        self.assertTrue(move.sudo().reversal_move_ids)

    def test_04_multi_role_composition_and_revocation(self):
        self._roles(self.r_ro, self.r_bill)
        self.assertTrue(self.env['account.move'].with_user(self.clerk).has_access('create'))
        self._roles(self.r_ro)                         # billing revoked: read stays (given by the other role)
        self.assertFalse(self.env['account.move'].with_user(self.clerk).has_access('create'))
        self.assertTrue(self.env['account.move'].with_user(self.clerk).has_access('read'))
        self._roles()                                  # everything revoked: immediately effective
        self.assertFalse(self.env['account.move'].with_user(self.clerk).has_access('read'))

    def test_05_profile_change_propagates_to_holders(self):
        self._roles(self.r_bill)
        self.p_bill.with_user(self.owner).write({'group_ids': [(6, 0, self.env.ref(
            'account.group_account_readonly').ids)]})
        self.env.invalidate_all()
        self.assertFalse(self.env['account.move'].with_user(self.clerk).has_access('create'))
        self.assertTrue(self.env['account.move'].with_user(self.clerk).has_access('read'))

    def test_06_export_routes_need_the_export_permission(self):
        self._roles(self.r_bill)
        self.authenticate(self.clerk.login, self.clerk.login)
        for route in ('/web/export/csv', '/web/export/xlsx'):
            res = self._export(route)
            self.assertNotIn(self.invoice.name, res.text, route)
            self.assertNotEqual(res.headers.get('Content-Type', '').split(';')[0],
                                'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', route)
        bad = self._rpc('account.move', 'export_data', [self.invoice.ids, ['name']])     # ORM path too
        self.assertIn('error', bad)
        with self.assertRaises(AccessError):
            self.invoice.with_user(self.clerk).export_data(['name'])
        self._roles(self.r_bill, self.r_export)
        res = self._export('/web/export/csv')
        self.assertEqual(res.status_code, 200)
        self.assertIn(self.invoice.name, res.text)
        res = self._export('/web/export/xlsx')
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.content.startswith(b'PK'))

    def test_07_json_rpc_denied_for_read_only(self):
        self._roles(self.r_ro)
        self.authenticate(self.clerk.login, self.clerk.login)
        ok = self._rpc('account.move', 'read', [self.invoice.ids, ['name']])
        self.assertEqual(ok['result'][0]['name'], self.invoice.name)
        bad = self._rpc('account.move', 'action_post', [self.draft.ids])
        self.assertIn('error', bad)
        bad = self._rpc('account.move', 'create', [self._new_invoice_vals()])
        self.assertIn('error', bad)
        self.assertEqual(self.draft.state, 'draft')

    def test_08_report_url_denied_without_access(self):
        self._roles()
        self.authenticate(self.clerk.login, self.clerk.login)
        res = self.url_open('/report/pdf/account.report_invoice/%d' % self.invoice.id)
        self.assertFalse(res.content.startswith(b'%PDF'))

    def test_09_cross_company_denied(self):
        other = self.setup_other_company()['company']
        foreign = self.env['account.move'].with_company(other).create({
            'move_type': 'out_invoice', 'partner_id': self.partner_a.id, 'company_id': other.id,
            'invoice_line_ids': [(0, 0, {'name': 'y', 'quantity': 1, 'price_unit': 7.0})]})
        self._roles(self.r_bill)
        Move = self.env['account.move'].with_user(self.clerk)
        self.assertFalse(Move.search([('id', '=', foreign.id)]))
        with self.assertRaises(AccessError):
            foreign.with_user(self.clerk).read(['name'])

    def test_10_escalation_refused(self):
        self._roles(self.r_bill)
        clerk = self.clerk.with_user(self.clerk)
        with self.assertRaises(AccessError):                       # cannot give itself a role
            clerk.nc_set_roles([self.r_export.id])
        with self.assertRaises(AccessError):                       # cannot edit a profile
            self.p_bill.with_user(self.clerk).write({'group_ids': [(4, self.env.ref('base.group_system').id)]})
        with self.assertRaises(AccessError):                       # cannot write its own groups
            clerk.sudo(False).write({'group_ids': [(4, self.env.ref('account.group_account_manager').id)]})
        self.assertFalse(self.clerk.has_group('account.group_account_manager'))
        self.assertFalse(self.owner.has_group('base.group_system'))

    def test_11_effective_access_report(self):
        self._roles(self.r_ro, self.r_bill)
        report = self.clerk.with_user(self.owner).nc_effective_access()
        text = json.dumps(report, default=str)
        self.assertIn('R14 Auditor', text)
        self.assertIn('R14 Billing', text)
        self.assertFalse(report.get('system_administrator'))
        with self.assertRaises(AccessError):
            self.clerk.with_user(self.clerk).nc_effective_access()
