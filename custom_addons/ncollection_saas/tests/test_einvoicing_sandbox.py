# -*- coding: utf-8 -*-
"""Linking a tenant to a test company of the operator's A-Cube Sandbox account, from the tenant form."""
import json
import os
import tempfile
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from ..models import einvoicing_sandbox
from .test_einvoicing_switch import SwitchCase

UUID = '11111111-2222-3333-4444-55555555555%d'
STRANGER = {'uuid': 'x', 'companies': {'1': {'tin': '1999999999', 'entities': [UUID % 9]}}}


@tagged('post_install', '-at_install')
class TestEInvoicingSandbox(SwitchCase):

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path, self.login = (os.path.join(folder.name, name) for name in ('bindings.json', 'sandbox.json'))
        with open(self.login, 'w', encoding='utf-8') as handle:
            handle.write('{}')
        self._save({'elsewhere': STRANGER})
        env = patch.dict(os.environ, {einvoicing_sandbox.BINDINGS_ENV: self.path,
                                      einvoicing_sandbox.ACCOUNT_ENV: self.login})
        env.start()
        self.addCleanup(env.stop)
        self.calls, self.said = [], [{'state': 'queued'}]
        call = patch.object(type(self.env['ncollection.tenant']), '_nc_admin_call', new=self._answer())
        call.start()
        self.addCleanup(call.stop)
        wait = patch.object(einvoicing_sandbox, 'WAIT_SECONDS', 0)
        wait.start()
        self.addCleanup(wait.stop)
        self.env['ncollection.einvoicing.sandbox.identity'].search([]).unlink()
        self.first, self.second = self.env['ncollection.einvoicing.sandbox.identity'].with_user(self.operator).create([
            {'name': 'Test A', 'tin': '1900000001', 'trn': '190000000100003', 'entity_uuid': UUID % 1},
            {'name': 'Test B', 'tin': '1900000002', 'trn': '190000000200003', 'entity_uuid': UUID % 2}])

    def _answer(self):
        case = self

        def call(tenant, method, payload=None):
            case.calls.append((method, payload))
            if method == 'einvoice_sandbox_link':
                return {'database_uuid': UUID % 7, 'company_id': 1}
            if method == 'einvoice_sandbox_check':
                return case.said[-1]
            return {'ok': True}
        return call

    def _save(self, data):
        with open(self.path, 'w', encoding='utf-8') as handle:
            json.dump(data, handle)

    def _file(self):
        with open(self.path, encoding='utf-8') as handle:
            return json.load(handle)

    def _linked(self):
        tenant = self._mine()
        self._switch_on(tenant)
        self.assertEqual(tenant.nc_sandbox_state, 'free')
        wizard = self.env['ncollection.tenant.einvoicing.sandbox.wizard'].with_user(self.operator).create(
            {'tenant_id': tenant.id})
        self.assertEqual(wizard.identity_id, self.first)
        wizard.action_confirm()
        tenant.invalidate_recordset()
        return tenant

    def test_link_check_and_unlink(self):
        tenant = self._linked()
        self.assertEqual(self._file(), {'elsewhere': STRANGER, tenant.database_name: {
            'uuid': UUID % 7, 'companies': {'1': {'tin': '1900000001', 'entities': [UUID % 1]}}}})
        self.assertEqual((tenant.nc_sandbox_state, tenant.nc_sandbox_identity_id), ('queued', self.first))
        self.assertEqual(self.calls[0][1]['customer']['tin'], '1900000002')
        self.said.append({'state': 'ok', 'name': 'Test A', 'status': 'Active'})
        tenant.action_nc_sandbox_check()
        tenant.invalidate_recordset()
        self.assertEqual((tenant.nc_sandbox_state, tenant.nc_sandbox_message), ('ok', 'Test A, Active'))
        tenant.action_nc_sandbox_unlink()
        tenant.invalidate_recordset()
        self.assertEqual(tenant.nc_sandbox_state, 'free')
        self.assertEqual(self._file(), {'elsewhere': STRANGER})

    def test_a_link_made_outside_this_screen_is_respected(self):
        """demouae was bound on the server by hand: registering and linking others must not disconnect it."""
        byhand = self._tenant()
        row = {'uuid': 'y', 'companies': {'1': {'tin': '1900000001', 'entities': [UUID % 1]}}}
        self._save({byhand.database_name: row, 'deletedtenant': {
            'uuid': 'z', 'companies': {'1': {'tin': '1900000002', 'entities': [UUID % 2]}}}})
        tenant = self._mine()
        self._switch_on(tenant)
        with self.assertRaises(UserError):
            tenant._nc_sandbox_link(self.first)
        self.assertFalse(self.calls)
        tenant._nc_sandbox_link(self.second)
        self.assertEqual(set(self._file()), {byhand.database_name, tenant.database_name})
        self.assertEqual(self._file()[byhand.database_name], row)

    def test_not_while_the_modules_are_being_installed(self):
        tenant = self._mine()
        self._switch_on(tenant)
        tenant.sudo().module_install_state = 'running'
        tenant.invalidate_recordset()
        self.assertEqual(tenant.nc_sandbox_state, 'installing')
        with self.assertRaises(UserError):
            tenant._nc_sandbox_link(self.first)
        self.assertFalse(self.calls)

    def test_a_second_identity_is_refused_before_the_workspace_is_touched(self):
        tenant = self._linked()
        self.calls.clear()
        with self.assertRaises(UserError):
            tenant._nc_sandbox_link(self.second)
        self.assertFalse(self.calls)

    def test_a_rollback_takes_the_line_back(self):
        tenant, before = self._linked(), self._file()
        self.env.cr.postrollback.clear()
        tenant.action_nc_sandbox_unlink()
        self.assertNotEqual(self._file(), before)
        self.env.cr.postrollback.run()
        self.assertEqual(self._file(), before)

    def test_a_link_cannot_come_in_as_a_default(self):
        tenant, Identity = self._mine(), self.env['ncollection.einvoicing.sandbox.identity'].with_user(self.operator)
        for default in ({'default_tenant_id': tenant.id}, {'default_database_uuid': UUID % 7}):
            with self.assertRaises(AccessError):
                Identity.with_context(**default).create({
                    'name': 'x', 'tin': '1900000005', 'trn': '190000000500003', 'entity_uuid': UUID % 5})

    def test_check_puts_a_lost_link_back(self):
        tenant = self._linked()
        os.remove(self.path)
        tenant.action_nc_sandbox_check()
        self.assertEqual(list(self._file()), [tenant.database_name])

    def test_a_missing_login_is_said_and_never_read(self):
        tenant = self._linked()
        os.remove(self.login)
        tenant.action_nc_sandbox_check()
        tenant.invalidate_recordset()
        self.assertEqual(tenant.nc_sandbox_state, 'failed')
        self.assertIn('login', tenant.nc_sandbox_message)

    def test_one_test_company_one_tenant(self):
        self._linked()
        other = self._mine()
        self._switch_on(other)
        with self.assertRaises(UserError):
            other._nc_sandbox_link(self.first)
        other._nc_sandbox_link(self.second)
        self.assertEqual(len(self._file()), 3)

    def test_refused_by_the_workspace_leaves_nothing_behind(self):
        tenant = self._mine()
        self._switch_on(tenant)

        def refuse(record, method, payload=None):
            raise UserError('This company already has posted accounting documents')
        with patch.object(type(tenant), '_nc_admin_call', new=refuse), self.assertRaises(UserError):
            tenant._nc_sandbox_link(self.first)
        self.assertFalse(self.first.tenant_id)
        self.assertEqual(self._file(), {'elsewhere': STRANGER})

    def test_not_before_it_is_switched_on_and_not_without_a_server_setup(self):
        tenant = self._mine()
        self.assertFalse(tenant.nc_sandbox_offered)
        with self.assertRaises(UserError):
            tenant._nc_sandbox_link(self.first)
        self._switch_on(tenant)
        with patch.dict(os.environ):
            del os.environ[einvoicing_sandbox.BINDINGS_ENV]
            tenant.invalidate_recordset()
            self.assertEqual(tenant.nc_sandbox_state, 'off')
            with self.assertRaises(UserError):
                tenant._nc_sandbox_link(self.first)

    def test_only_this_tenants_administrator_and_only_through_the_form(self):
        tenant = self._linked()
        with self.assertRaises(AccessError):
            self.second.write({'tenant_id': tenant.id})
        with self.assertRaises(AccessError):
            self.second.write({'database_name': 'balancecloud'})
        for call in (lambda: self.first.write({'tin': '1900000003'}), self.first.unlink):
            with self.assertRaises(UserError):
                call()
        tenant.sudo().platform_admin_ids = [(6, 0, self.env.user.ids)]
        for call in (tenant.action_nc_sandbox_open, tenant.action_nc_sandbox_check, tenant.action_nc_sandbox_unlink,
                     lambda: tenant._nc_sandbox_link(self.second)):
            with self.assertRaises(AccessError):
                call()

    def test_an_unreadable_file_is_left_alone(self):
        tenant = self._linked()
        with open(self.path, 'w', encoding='utf-8') as handle:
            handle.write('{broken')
        with self.assertRaises(UserError):
            tenant.action_nc_sandbox_check()
        with open(self.path, encoding='utf-8') as handle:
            self.assertEqual(handle.read(), '{broken')

    def test_identifiers_have_their_shape(self):
        for vals in ({'tin': '123'}, {'trn': '123'}, {'entity_uuid': '../../etc'}):
            with self.assertRaises(ValidationError):
                self.second.write(vals)
