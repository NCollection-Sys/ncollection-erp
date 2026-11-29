# -*- coding: utf-8 -*-
"""Balance on invoices / bills / payments opens the partner Summary of the document's partner, company and side."""
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDocumentBalance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_partner = cls.env['res.partner'].create({'name': 'Balance Co', 'is_company': True})
        cls.person = cls.env['res.partner'].create({'name': 'Balance Person', 'parent_id': cls.company_partner.id})

    def _filters(self, action):
        self.assertEqual(action['tag'], 'ncollection_account_reports.report_viewer')
        self.assertEqual(action['context']['nc_report_model'], 'ncollection.account.report.statement')
        return action['context']['nc_report_filters']

    def _move(self, move_type, partner):
        return self.env['account.move'].new({'move_type': move_type, 'partner_id': partner.id,
                                             'company_id': self.env.company.id})

    def test_a_customer_invoice_opens_the_receivable_summary_of_the_commercial_partner(self):
        move = self.env['account.move'].create({'move_type': 'out_invoice', 'partner_id': self.person.id})
        filters = self._filters(move.action_nc_partner_balance())
        self.assertEqual(filters['partner_ids'], [self.company_partner.id])
        self.assertEqual(filters['partner_scope'], 'receivable')
        self.assertEqual(filters['company_id'], move.company_id.id)

    def test_a_vendor_bill_opens_the_payable_summary(self):
        move = self.env['account.move'].create({'move_type': 'in_invoice', 'partner_id': self.company_partner.id})
        self.assertEqual(self._filters(move.action_nc_partner_balance())['partner_scope'], 'payable')

    def test_payments_follow_their_partner_type(self):
        journal = self.env['account.journal'].search([('type', 'in', ('bank', 'cash')),
                                                      ('company_id', '=', self.env.company.id)], limit=1)
        if not journal:
            return
        for partner_type, scope in (('customer', 'receivable'), ('supplier', 'payable')):
            payment = self.env['account.payment'].create({
                'partner_type': partner_type, 'payment_type': 'inbound' if partner_type == 'customer' else 'outbound',
                'partner_id': self.company_partner.id, 'amount': 10, 'journal_id': journal.id})
            self.assertEqual(self._filters(payment.action_nc_partner_balance())['partner_scope'], scope)

    def test_no_partner_or_a_plain_entry_never_opens_a_misleading_statement(self):
        move = self.env['account.move'].create({'move_type': 'out_invoice'})
        with self.assertRaises(UserError):
            move.action_nc_partner_balance()
        entry = self.env['account.move'].create({'move_type': 'entry', 'partner_id': self.company_partner.id})
        with self.assertRaises(UserError):
            entry.action_nc_partner_balance()
