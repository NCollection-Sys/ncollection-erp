# -*- coding: utf-8 -*-
"""Requirements 04 / 13: Transaction Type from the source document (never the sign), the original Description, the
column arrangement applied identically to the report payload and its exports, and preferences that stay per user."""
from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import new_test_user, tagged


@tagged('post_install', '-at_install')
class TestColumnsAndDescriptor(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.inv = cls.env['account.move'].create({
            'move_type': 'out_invoice', 'partner_id': cls.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'name': 'Consulting for March - phase 2 of the long project',
                                                 'quantity': 1, 'price_unit': 500.0, 'tax_ids': []})]})
        cls.inv.action_post()
        cls.Pref = cls.env['ncollection.list.column.pref']

    def _payment(self, ptype, partner_type, memo):
        pay = self.env['account.payment'].create({'payment_type': ptype, 'partner_type': partner_type,
                                                  'partner_id': self.partner_a.id, 'amount': 10.0, 'memo': memo})
        pay.action_post()
        return pay

    def test_transaction_type_from_the_document_not_the_sign(self):
        self.assertEqual(self.inv.nc_transaction_type, 'sales_invoice')
        cases = {('inbound', 'customer'): 'customer_receipt', ('outbound', 'customer'): 'customer_payment',
                 ('outbound', 'supplier'): 'supplier_payment', ('inbound', 'supplier'): 'vendor_refund'}
        for (ptype, ptn), expected in cases.items():
            pay = self._payment(ptype, ptn, 'memo %s %s' % (ptype, ptn))
            self.assertEqual(pay.nc_transaction_type, expected)
            self.assertEqual(pay.move_id.nc_transaction_type, expected)
            self.assertEqual(pay.move_id.line_ids[0].nc_transaction_type, expected)
        refund = self.inv._reverse_moves()
        self.assertEqual(refund.nc_transaction_type, 'credit_note')

    def test_description_is_the_original_text_never_the_number(self):
        self.assertEqual(self.inv.nc_description, 'Consulting for March - phase 2 of the long project')
        pay = self._payment('inbound', 'customer', 'Advance for project X')
        self.assertEqual(pay.nc_description, 'Advance for project X')
        self.assertEqual(pay.move_id.nc_description, 'Advance for project X')
        receivable = self.inv.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        self.assertNotEqual(receivable.nc_description, self.inv.name)

    def test_ledger_rows_carry_type_and_full_description(self):
        data = self.env['ncollection.report.service'].nc_report_run('ncollection.account.report.general.ledger', {
            'date_from': str(fields.Date.today()), 'date_to': str(fields.Date.today())})
        keys = [c['key'] for c in data['columns']]
        self.assertIn('transaction_type', keys)
        row = next(r for r in data['rows'] if r.get('move_id') == self.inv.id and r.get('label'))
        self.assertIn('Consulting for March', row['label'])

    def test_report_arrangement_reaches_screen_and_export(self):
        key = 'ncollection.account.report.general.ledger|report'
        self.Pref.nc_save(key, ['label', 'date'], ['journal_name', 'partner_name'], {}, 'user')
        Service = self.env['ncollection.report.service']
        data = Service.nc_report_run('ncollection.account.report.general.ledger', {
            'date_from': str(fields.Date.today()), 'date_to': str(fields.Date.today())})
        keys = [c['key'] for c in data['columns']]
        self.assertEqual(keys[:2], ['label', 'date'])
        self.assertNotIn('journal_name', keys)
        wizard = self.env['ncollection.account.report.general.ledger'].browse(data['wizard']['id'])
        self.assertEqual([c['key'] for c in wizard._nc_columns_effective()], keys, 'export uses the same columns')
        self.Pref.nc_reset(key)
        self.assertIn('journal_name', [c['key'] for c in wizard._nc_columns_effective()])

    def test_preferences_are_per_user_and_company_default_needs_admin(self):
        clerk = new_test_user(self.env, login='colclerk', groups='base.group_user,account.group_account_invoice')
        key = 'account.move|123'
        self.Pref.with_user(clerk).nc_save(key, ['name'], ['ref'], {'name': 300}, 'user')
        self.assertEqual(self.Pref.with_user(clerk).nc_get(key)['widths'], {'name': 300})
        self.assertEqual(self.Pref.nc_get(key)['source'], 'view', 'another user never sees it')
        with self.assertRaises(AccessError):
            self.Pref.with_user(clerk).nc_save(key, [], [], {}, 'company')
        with self.assertRaises(ValidationError):
            self.Pref.nc_get('no.such.model|1')
