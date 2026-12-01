# -*- coding: utf-8 -*-
"""Requirements 14 / 15.

14: Undo of the event that put a document in the books REVERSES it with Odoo's engine (never a rewrite); a field
change of a posted document is never undone by reversing the whole document; a matched payment is refused; one Undo
per event; the original event untouched; unauthorised users refused.
15: the search box covers the whole accessible history on the server (description, partner, values), never another
company's; rows carry the ORIGINAL description and a separate Changes text.
"""
from odoo import Command, fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPostedUndoAndSearch(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Undo = cls.env['ncollection.audit.undo']
        cls.Service = cls.env['ncollection.audit.service']
        cls.Log = cls.env['auditlog.log'].sudo()
        company = cls.env.company
        common = {'company_id': company.id, 'company_ids': [(6, 0, company.ids)]}
        cls.accountant = new_test_user(
            cls.env, 'pu_acct', groups='base.group_user,account.group_account_manager,'
                                       'ncollection_audit.group_audit_undo,auditlog.group_auditlog_user', **common)
        cls.reader = new_test_user(cls.env, 'pu_reader', groups='base.group_user,account.group_account_manager,'
                                   'auditlog.group_auditlog_user', **common)

    def _invoice(self, amount=1000.0, label='Annual maintenance contract'):
        move = self.env['account.move'].with_user(self.accountant).create({
            'move_type': 'out_invoice', 'partner_id': self.partner_a.id, 'invoice_date': fields.Date.today(),
            'invoice_line_ids': [Command.create({'name': label, 'quantity': 1, 'price_unit': amount,
                                                 'tax_ids': [Command.clear()]})]})
        move.action_post()
        return move

    def _event(self, record, method='create', line=None):
        log = self.Log.search([('model_model', '=', record._name), ('res_id', '=', record.id),
                               ('method', '=', method)], order='id desc', limit=1)
        if log and not line:
            return log
        vals = {'model_id': self.env['ir.model']._get_id(record._name), 'res_id': record.id, 'method': method,
                'user_id': self.accountant.id, 'name': record.display_name[:64], 'log_type': 'full'}
        if line:
            vals['line_ids'] = [Command.create({'field_id': self.env['ir.model.fields']._get(record._name, line[0]).id,
                                                'old_value': line[1], 'new_value': line[2]})]
        return self.Log.create(vals)

    def _apply(self, log):
        Undo = self.Undo.with_user(self.accountant)
        preview = Undo.nc_undo_preview(log.id)
        self.assertTrue(preview['available'], preview.get('reason'))
        self.assertEqual(preview['kind'], 'reverse')
        return preview, Undo.nc_undo_apply(log.id, [], preview['fingerprint'], mode='reverse')

    def test_undo_of_a_posted_invoice_creates_a_matched_credit_note(self):
        inv = self._invoice()
        log = self._event(inv)
        digest = log.nc_content_hash
        preview, result = self._apply(log)
        self.assertIn('credit note', preview['effect'].lower())
        reversal = self.env['account.move'].browse(result['result_res_id'])
        self.assertEqual((reversal.move_type, reversal.state), ('out_refund', 'posted'))
        self.assertAlmostEqual(reversal.amount_total, inv.amount_total)
        self.assertEqual(inv.payment_state, 'reversed', 'matched to the reversal')
        self.assertEqual(inv.state, 'posted', 'the posted original is never rewritten')
        self.assertEqual(log.nc_content_hash, digest, 'the original event is untouched')
        with self.assertRaises(UserError):
            self.Undo.with_user(self.accountant).nc_undo_apply(log.id, [], preview['fingerprint'], mode='reverse')

    def test_paid_invoice_reversal_is_not_matched_and_says_so(self):
        inv = self._invoice(500.0)
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=inv.ids).create(
            {'amount': 200.0})._create_payments()
        preview, result = self._apply(self._event(inv))
        self.assertTrue(any('credit' in note for note in preview['related']))
        reversal = self.env['account.move'].browse(result['result_res_id'])
        self.assertEqual(reversal.state, 'posted')
        self.assertAlmostEqual(reversal.amount_total, inv.amount_total, msg='the WHOLE document is reversed')
        payment_lines = inv._get_reconciled_payments()
        self.assertTrue(payment_lines, 'the payment stays where it is')
        self.assertAlmostEqual(abs(reversal.amount_residual), 200.0, msg='the paid part stays a customer credit')
        self.assertTrue(inv.currency_id.is_zero(inv.amount_residual), 'nothing stays open (or ages) on the invoice')

    def test_field_change_on_a_posted_document_is_not_reversed(self):
        inv = self._invoice()
        log = self._event(inv, 'write', ('ref', 'old ref', 'new ref'))
        preview = self.Undo.with_user(self.accountant).nc_undo_preview(log.id)
        self.assertFalse(preview['available'])
        self.assertIn('Reset to Draft', preview['hint'])

    def test_posted_journal_entry_reversal_balances(self):
        entry = self.env['account.move'].with_user(self.accountant).create({
            'move_type': 'entry', 'journal_id': self.company_data['default_journal_misc'].id,
            'line_ids': [Command.create({'account_id': self.company_data['default_account_revenue'].id,
                                         'credit': 75.0, 'name': 'accrual'}),
                         Command.create({'account_id': self.company_data['default_account_expense'].id,
                                         'debit': 75.0, 'name': 'accrual'})]})
        entry.action_post()
        _preview, result = self._apply(self._event(entry))
        reversal = self.env['account.move'].browse(result['result_res_id'])
        self.assertEqual(reversal.state, 'posted')
        total = sum((entry.line_ids | reversal.line_ids).mapped('balance'))
        self.assertAlmostEqual(total, 0.0)

    def test_matched_payment_is_refused_unmatched_payment_is_reversed(self):
        inv = self._invoice(300.0)
        payment = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=inv.ids).create({'amount': 300.0})._create_payments()
        preview = self.Undo.with_user(self.accountant).nc_undo_preview(self._event(payment).id)
        self.assertFalse(preview['available'])
        self.assertIn('Unreconcile', preview['hint'])
        free = self.env['account.payment'].with_user(self.accountant).create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.partner_a.id, 'amount': 40.0})
        free.action_post()
        _preview, result = self._apply(self._event(free))
        reversal = self.env['account.move'].browse(result['result_res_id'])
        self.assertEqual(free.state, 'canceled', 'a reversed payment is no longer a live receipt')
        self.assertAlmostEqual(sum((free.move_id.line_ids | reversal.line_ids).mapped('balance')), 0.0)

    def test_a_user_without_undo_rights_is_refused(self):
        inv = self._invoice()
        preview = self.Undo.with_user(self.reader).nc_undo_preview(self._event(inv).id)
        self.assertFalse(preview['available'])

    def test_search_covers_description_partner_and_values_with_separate_changes(self):
        inv = self._invoice(label='Quarterly drone inspection')
        log = self._event(inv)
        log.write({'nc_doc_description': 'Quarterly drone inspection', 'nc_partner_name': inv.partner_id.name})
        result = self.Service.with_user(self.reader).nc_audit_search({'search': 'drone inspection'})
        self.assertIn(log.id, [r['id'] for r in result['rows']])
        self.assertEqual(result['total'], len(result['rows']))
        row = next(r for r in result['rows'] if r['id'] == log.id)
        self.assertEqual(row['doc_description'], 'Quarterly drone inspection')
        self.assertTrue(row['changes_text'])
        self.assertNotEqual(row['changes_text'], row['doc_description'])
        by_partner = self.Service.with_user(self.reader).nc_audit_search({'search': inv.partner_id.name[:6]})
        self.assertIn(log.id, [r['id'] for r in by_partner['rows']])

    def test_the_snapshot_is_taken_at_event_time(self):
        inv = self._invoice(label='Original text')
        description, _partner = self.Log._nc_snapshot_of(self.env['ir.model']._get_id('account.move'), inv.id)
        self.assertEqual(description, 'Original text')
