# -*- coding: utf-8 -*-
"""The shape of a TRN and its owner are two different statements, and only the authority's lookup makes the second."""

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

GOOD, OTHER = '100123456789003', '100987654321003'


@tagged('post_install', '-at_install')
class TestTrnCheck(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({'name': 'Gulf Trading L.L.C', 'nc_trn': GOOD})
        cls.clerk = new_test_user(cls.env, 'trn_clerk', groups='base.group_user,account.group_account_invoice')
        cls.stranger = new_test_user(cls.env, 'trn_stranger', groups='base.group_user')

    def _record(self, user=None, **vals):
        wizard = self.env['ncollection.trn.check.wizard'].with_user(user or self.clerk).create(
            {'partner_id': self.partner.id, 'result': 'verified', 'registered_name': 'GULF TRADING LLC', **vals})
        return wizard.action_record()

    def test_a_valid_shape_is_not_an_owner(self):
        self.assertEqual((self.partner.nc_trn_format, self.partner.nc_trn_ownership), ('valid', 'unchecked'))
        self.partner.nc_trn = '200123456789001'
        self.assertEqual(self.partner.nc_trn_format, 'unusual')
        with self.assertRaises(ValidationError):
            self._record()
        self.partner.nc_trn = False
        self.assertEqual((self.partner.nc_trn_format, self.partner.nc_trn_ownership), (False, False))
        with self.assertRaises(UserError):
            self._record()

    def test_verified_needs_the_authority_and_its_name(self):
        with self.assertRaises(ValidationError):
            self._record(source='certificate')
        with self.assertRaises(ValidationError):
            self._record(registered_name=' ')
        with self.assertRaises(ValidationError):
            self._record(registered_name='Somebody Else LLC')
        self.assertEqual(self.partner.nc_trn_ownership, 'unchecked')
        self._record(source='certificate', result='pending')
        self.assertEqual(self.partner.nc_trn_ownership, 'pending')
        self._record()  # spelling, dots and capitals are not another name
        self.assertEqual(self.partner.nc_trn_ownership, 'verified')
        check = self.partner.nc_trn_check_ids[0]
        self.assertEqual((check.checked_by, check.trn, check.source), (self.clerk, GOOD, 'fta'))
        with self.assertRaises(ValidationError):
            self._record(result='failed')  # a failure says why
        self._record(result='failed', note='The lookup shows another business.')
        self.assertEqual(self.partner.nc_trn_ownership, 'failed')
        self.assertIn(self.partner, self.env['res.partner'].search([('nc_trn_ownership', '=', 'failed')]))

    def test_a_check_is_about_one_number(self):
        self._record()
        self.partner.nc_trn = OTHER
        self.assertEqual(self.partner.nc_trn_ownership, 'unchecked')
        self.partner.nc_trn = GOOD
        self.assertEqual(self.partner.nc_trn_ownership, 'verified')
        self.assertFalse(self.partner.copy().nc_trn_ownership)

    def test_nobody_writes_a_verification_directly(self):
        self._record()
        check = self.partner.nc_trn_check_ids
        with self.assertRaises(UserError):
            check.sudo().write({'result': 'failed'})
        for action in (
                lambda env: env['ncollection.trn.check'].create({
                    'partner_id': self.partner.id, 'trn': GOOD, 'result': 'verified', 'source': 'fta'}),
                lambda env: check.with_env(env).unlink()):
            with self.assertRaises(UserError):  # an AccessError is one
                action(self.env(user=self.clerk))
        for attempt in (lambda: self._record(user=self.stranger),
                        lambda: check.with_user(self.stranger).read(['trn'])):
            with self.assertRaises(AccessError):
                attempt()

    def test_a_state_without_a_check_cannot_be_written(self):
        self.clerk.group_ids += self.env.ref('base.group_partner_manager')
        partners = self.env['res.partner'].with_user(self.clerk)
        for attempt in (
                lambda: self.partner.with_user(self.clerk).write({'nc_trn_ownership': 'verified'}),
                lambda: partners.with_context(default_nc_trn_ownership='verified').create(
                    {'name': 'Forged', 'nc_trn': GOOD, 'nc_trn_ownership': 'verified'})):
            attempt()
            self.env.flush_all()
            self.env.invalidate_all()
            self.assertFalse(partners.search([('nc_trn_ownership', '=', 'verified'), ('nc_trn', '=', GOOD)]))
        self.assertEqual(self.partner.nc_trn_ownership, 'unchecked')
        self.assertIn(self.partner, partners.search([('nc_trn_ownership', '!=', 'verified')]))
        self.assertIn(self.partner, partners.search([('nc_trn_ownership', 'in', ['unchecked', 'failed'])]))

    def test_a_check_is_about_the_number_and_the_name_that_were_seen(self):
        wizard = self.env['ncollection.trn.check.wizard'].with_user(self.clerk).create(
            {'partner_id': self.partner.id, 'result': 'verified', 'registered_name': 'Gulf Trading LLC'})
        self.env.flush_all()  # as at the end of the request that opened the window
        self.partner.nc_trn = OTHER
        with self.assertRaises(UserError):
            wizard.action_record()
        self.partner.nc_trn = GOOD
        wizard.with_context(default_checked_at='2020-01-01 00:00:00').action_record()
        self.assertGreater(self.partner.nc_trn_check_ids.checked_at.year, 2020)
        self.assertEqual(self.partner.nc_trn_ownership, 'verified')
        self.partner.name = 'Another Business LLC'
        self.assertEqual(self.partner.nc_trn_ownership, 'unchecked')

    def test_the_window_does_not_read_contacts_of_another_company(self):
        self.partner.company_id = self.env['res.company'].create({'name': 'Another company'})
        with self.assertRaises(AccessError):
            self.env['ncollection.trn.check.wizard'].with_user(self.clerk).create(
                {'partner_id': self.partner.id, 'result': 'pending'}).read(['partner_name', 'trn'])

    def test_a_check_stays_with_the_companies_of_its_contact(self):
        other = self.env['res.company'].create({'name': 'Another company'})
        self._record()
        self.partner.company_id = other
        self.assertFalse(self.env['ncollection.trn.check'].with_user(self.clerk).search(
            [('partner_id', '=', self.partner.id)]))
