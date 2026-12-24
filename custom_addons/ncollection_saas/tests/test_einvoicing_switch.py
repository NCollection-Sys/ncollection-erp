# -*- coding: utf-8 -*-
"""The tenant form's UAE E-Invoicing switch, and the check that must run beside a live server."""
from unittest.mock import patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged

from ..models.einvoicing_switch import ADAPTER, ENGINE


class SwitchCase(TransactionCase):

    def setUp(self):
        super().setUp()
        self.plan = self.env['ncollection.subscription.plan'].create(
            {'name': 'SwitchAcct', 'code': 'SWITCHACCT', 'max_users': 5, 'allowed_module_names': 'account'})
        self.ae, self.us, self.seq = self.env.ref('base.ae'), self.env.ref('base.us'), 0
        pusher = patch.object(type(self.env['ncollection.tenant']), '_nc_push_entitlement_change', new=lambda t: None)
        pusher.start()
        self.addCleanup(pusher.stop)
        self.operator = self.env['res.users'].create({
            'name': 'Switch Operator', 'login': 'switch-operator',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ncollection_subscription.group_platform_admin').id])]})

    def _tenant(self, country=None, state='done', message='already ae/AED'):
        self.seq += 1
        return self.env['ncollection.tenant'].create({
            'company_name': 'Switch Co', 'database_name': 'switchco%d' % self.seq, 'plan_id': self.plan.id,
            'country_id': (country or self.ae).id, 'database_status': 'ready',
            'localization_applied_state': state, 'localization_applied_message': message})

    def _mine(self, **kw):
        tenant = self._tenant(**kw)
        tenant.sudo().platform_admin_ids = [(6, 0, self.operator.ids)]
        return tenant.with_user(self.operator)

    def _switch_on(self, tenant, **kw):
        self.env['ncollection.tenant.einvoicing.wizard'].with_user(self.operator).create(
            dict({'tenant_id': tenant.id, 'reason': 'Owner demo'}, **kw)).action_confirm()
        tenant.invalidate_recordset()


@tagged('post_install', '-at_install')
class TestEInvoicingSwitch(SwitchCase):

    def test_on_and_off_for_this_tenant_only(self):
        tenant, other = self._mine(), self._mine()
        self.assertEqual(tenant.nc_einvoicing_state, 'ready')
        self._switch_on(tenant)
        self.assertEqual(tenant.nc_einvoicing_state, 'on')
        self.assertTrue({ENGINE, ADAPTER} <= set(tenant._nc_effective_module_list()))
        self.assertEqual(other.nc_einvoicing_state, 'ready')
        tenant.action_nc_einvoicing_off()
        tenant.invalidate_recordset()
        self.assertEqual(tenant.nc_einvoicing_state, 'ready')
        self.assertFalse({ENGINE, ADAPTER} & set(tenant._nc_effective_module_list()))

    def test_the_engine_alone(self):
        tenant = self._mine()
        self._switch_on(tenant, adapter=False)
        self.assertNotIn(ADAPTER, tenant._nc_effective_module_list())

    def test_unverified_books_say_what_is_missing_and_are_refused(self):
        tenant = self._mine(state='none', message='')
        self.assertEqual(tenant.nc_einvoicing_state, 'blocked')
        self.assertTrue(tenant.nc_einvoicing_note)
        with self.assertRaises(ValidationError):
            self._switch_on(tenant)

    def test_another_country_has_no_switch(self):
        tenant = self._mine(country=self.us, message='already us/USD')
        self.assertEqual(tenant.nc_einvoicing_state, 'na')
        with self.assertRaises(ValidationError):
            self._switch_on(tenant)

    def test_an_administrator_who_is_not_on_the_allow_list_is_refused(self):
        tenant = self._mine()
        tenant.sudo().platform_admin_ids = [(6, 0, self.env.user.ids)]
        for call in (tenant.action_nc_einvoicing_open, tenant.action_nc_einvoicing_off,
                     lambda: tenant._nc_einvoicing_on('x')):
            with self.assertRaises(AccessError):
                call()

    def test_the_override_row_itself_obeys_the_allow_list(self):
        tenant, Override = self._mine(), self.env['ncollection.tenant.module.override'].with_user(self.operator)
        self._switch_on(tenant)
        rows = Override.search([('tenant_id', '=', tenant.id)])
        tenant.sudo().platform_admin_ids = [(6, 0, self.env.user.ids)]
        for call in (lambda: rows.write({'active': False}), rows.unlink,
                     lambda: Override.create({'tenant_id': self._tenant().id, 'module_name': ENGINE, 'mode': 'enable',
                                              'reason': 'x'})):
            with self.assertRaises(AccessError):
                call()
        # another application's row stays what it was: any platform administrator's
        self.assertTrue(Override.create({'tenant_id': tenant.id, 'module_name': 'crm', 'mode': 'disable'}))

    def test_it_can_be_switched_off_after_the_books_stopped_being_verified(self):
        tenant = self._mine()
        self._switch_on(tenant)
        tenant.sudo().localization_applied_state = 'refused'
        tenant.invalidate_recordset()
        self.assertEqual((tenant.nc_einvoicing_state, tenant.nc_einvoicing_switched), ('blocked', True))
        tenant.action_nc_einvoicing_off()
        tenant.invalidate_recordset()
        self.assertFalse(tenant.nc_einvoicing_switched)

    def test_the_books_check_never_starts_a_server(self):
        """The button runs inside the live server: without --no-http the child binds the same port and dies."""
        tenant = self._tenant(state='none', message='')
        with patch.object(type(tenant), '_run_odoo_subprocess',
                          return_value='LOCALIZATION_APPLIED=already ae/AED') as run:
            tenant.action_apply_localization()
        self.assertIn('--no-http', run.call_args.args[0])
        self.assertTrue(tenant._nc_books_verified())
