# -*- coding: utf-8 -*-
"""The platform turns a workspace into an A-Cube SANDBOX test company (models/sandbox_setup.py)."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.queue_job.tests.common import trap_jobs

A = {'name': 'Test A', 'tin': '1900000001', 'trn': '190000000100003'}
B = {'name': 'Test B', 'tin': '1900000002', 'trn': '190000000200003'}
ACTOR = {'ref': 'u7', 'name': 'Platform'}


@tagged('post_install', '-at_install')
class TestSandboxSetup(TransactionCase):

    def setUp(self):
        super().setUp()
        channel = self.env['res.users'].create({
            'name': 'sync', 'login': 'sync-sandbox', 'group_ids': [
                Command.set([self.env.ref('ncollection_core.group_config_sync').id,
                             self.env.ref('base.group_user').id])]})
        self.service = self.env['ncollection.admin.service'].with_user(channel)
        self.company = self.env['res.company'].create(
            {'name': 'New Co', 'country_id': self.env.ref('base.ae').id, 'currency_id': self.env.ref('base.AED').id})
        self.env['account.chart.template'].try_loading('ae', company=self.company, install_demo=False)
        # the test database holds other companies and their documents; a workspace holds this one
        for model, field in (('res.company', 'id'), ('account.move', 'company_id'),
                             ('ncollection.einvoice.provider', 'company_id'),
                             ('ncollection.einvoice.submission', 'provider_id.company_id')):
            self._only_mine(model, field)

    def _only_mine(self, model, field):
        cls, company = type(self.env[model]), self.company
        search, count = cls.search, cls.search_count

        def mine(domain):
            return [(field, '=', company.id)] + list(domain)
        for name, new in (
                ('search', lambda s, domain, *a, **kw: search(s, mine(domain), *a, **kw)),
                ('search_count', lambda s, domain, *a, **kw: count(s, mine(domain), *a, **kw))):
            patcher = patch.object(cls, name, new=new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _link(self, company=A, customer=B):
        return self.service.einvoice_sandbox_link({'actor': ACTOR, 'company': company, 'customer': customer})

    def _provider(self):
        return self.env['ncollection.einvoice.provider'].search([])

    def _post(self):
        move = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.env['res.partner'].create({'name': 'x'}).id,
            'invoice_date': '2026-12-24', 'invoice_line_ids': [Command.create({
                'name': 'x', 'price_unit': 10, 'tax_ids': [Command.set(self.company.account_sale_tax_id.ids)]})]})
        move.action_post()
        return move

    def test_a_new_company_is_prepared_once(self):
        answer = self._link()
        self.assertEqual(answer['company_id'], self.company.id)
        partner, provider = self.company.partner_id, self._provider()
        self.assertEqual((self.company.name, partner.nc_tin, partner.nc_trn), ('Test A', A['tin'], A['trn']))
        self.assertEqual(provider._nc_environment(), 'acube:sandbox')
        self.assertFalse(provider.nc_is_live)
        maps = self.env['ncollection.einvoice.tax.map'].search([('company_id', '=', self.company.id)])
        self.assertIn(self.company.account_sale_tax_id, maps.tax_id)
        self.assertLessEqual({'S', 'Z'}, set(maps.mapped('pint_category')))
        customer = self.env['res.partner'].search([('nc_tin', '=', B['tin'])])
        self.assertEqual(customer.name, 'Test B')
        self.assertFalse(self._post().name.startswith('INV/'), 'numbers of earlier tests must not come back')
        self._link()  # now with a posted document, but it is a test company already
        self.assertEqual(self.env['res.partner'].search([('nc_tin', '=', B['tin'])]), customer)
        self.assertEqual(self._provider(), provider)

    def test_a_company_with_posted_documents_is_refused(self):
        self._post()
        with self.assertRaises(UserError):
            self._link()
        self.assertEqual(self.company.name, 'New Co')
        self.assertFalse(self._provider())

    def test_a_company_with_its_own_tax_number_is_refused(self):
        self.company.partner_id.write({'nc_tin': '1555555555', 'nc_trn': '155555555500003'})
        with self.assertRaises(UserError):
            self._link()
        self.assertEqual(self.company.name, 'New Co')

    def test_a_test_company_that_went_real_is_refused(self):
        self._link()
        self.company.partner_id.write({'nc_tin': '1555555555', 'nc_trn': '155555555500003'})
        self._post()
        with self.assertRaises(UserError):
            self._link()
        self.assertEqual(self.company.partner_id.nc_tin, '1555555555')

    def test_a_production_company_is_refused(self):
        self.env['ncollection.einvoice.provider'].create({
            'name': 'Real', 'company_id': self.company.id, 'adapter': 'acube', 'nc_acube_environment': 'production'})
        with self.assertRaises(UserError):
            self._link()

    def test_check_asks_in_a_job_and_answers_what_is_known(self):
        call = self.service.einvoice_sandbox_check
        with self.assertRaises(UserError):
            call({'actor': ACTOR, 'start': True})
        self._link()
        with trap_jobs() as trap:
            self.assertEqual(call({'actor': ACTOR, 'start': True})['state'], 'queued')
            trap.assert_jobs_count(1)
        self._provider().write({'nc_acube_check': 'ok', 'nc_acube_entity_name': 'Test A',
                                'nc_acube_entity_status': 'Active'})
        self.assertEqual(call({'actor': ACTOR, 'start': False}),
                         {'state': 'ok', 'error': '', 'name': 'Test A', 'status': 'Active'})
        self.assertEqual(self.service.einvoice_sandbox_unlink({'actor': ACTOR}), {'ok': True})

    def test_the_platform_channel_only_and_well_formed_only(self):
        for method, vals in (('link', {'company': A}), ('check', {}), ('unlink', {})):
            with self.assertRaises(AccessError):
                getattr(self.env['ncollection.admin.service'].with_user(self.env.ref('base.user_admin')),
                        'einvoice_sandbox_%s' % method)(dict(vals, actor=ACTOR))
        for company in (None, dict(A, tin='12'), dict(A, extra=1), dict(A, name=' ')):
            with self.assertRaises(UserError):
                self._link(company)
