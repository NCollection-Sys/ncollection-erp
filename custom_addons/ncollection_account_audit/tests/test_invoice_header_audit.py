# -*- coding: utf-8 -*-
"""R12 (release twelve): invoice HEADER changes are audited (OCA auditlog cannot audit account.move, #431)."""
from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.ncollection_account_audit.models.invoice_header_audit import header_text

HEADER = 'ncollection.invoice.header.audit'


@tagged('post_install', '-at_install')
class TestInvoiceHeaderAudit(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Header = cls.env[HEADER]
        cls.plain = cls.env['res.users'].create({
            'name': 'hdr_plain', 'login': 'hdr_plain', 'password': 'Hdr-Plain-Pass1!',
            'group_ids': [Command.set([cls.env.ref('base.group_user').id])]})

    def _invoice(self, post=False):
        return self.init_invoice('out_invoice', amounts=[100.0], invoice_date='2026-03-01', post=post)

    def _rows(self, invoice):
        return self.Header.search([('res_id', '=', invoice.id)], order='id')

    def test_customer_dates_and_reference_changes_are_recorded_old_and_new(self):
        invoice = self._invoice()
        self.assertFalse(self._rows(invoice), 'creating is the amount audit\'s "created" entry, not a header change')
        old_partner = invoice.partner_id.display_name
        invoice.write({'partner_id': self.partner_b.id, 'invoice_date': '2026-03-05', 'ref': 'PO-77'})
        rows = self._rows(invoice)
        by_field = {row.field_name: row for row in rows}
        self.assertEqual(by_field['partner_id'].old_value, old_partner)
        self.assertEqual(by_field['partner_id'].new_value, self.partner_b.display_name)
        self.assertEqual(by_field['invoice_date'].old_value, '2026-03-01')
        self.assertEqual(by_field['invoice_date'].new_value, '2026-03-05')
        self.assertEqual(by_field['ref'].new_value, 'PO-77')
        row = by_field['ref']
        self.assertEqual(row.user_id, self.env.user)
        self.assertEqual(row.company_id, invoice.company_id)
        self.assertEqual(row.move_id, invoice)
        self.assertTrue(row.logged_at)
        self.assertFalse(self.Header.browse(rows.ids).nc_verify(), 'every digest matches')

    def test_no_op_writes_record_nothing_and_a_recompute_is_recorded_as_stored(self):
        invoice = self._invoice()
        invoice.write({'ref': False, 'narration': 'a note'})
        self.assertFalse(self._rows(invoice), 'a note or an unchanged value is not a header change')
        invoice.invoice_line_ids[0].price_unit = 250.0
        # an amount edit can make Odoo recompute and STORE a header field (the due date follows the payment term):
        # that is a real change of the saved invoice, recorded exactly as it is now stored - nothing else is
        invoice.invalidate_recordset()
        for row in self._rows(invoice):
            self.assertEqual(row.new_value, header_text(invoice.sudo(), row.field_name), row.field_name)
            self.assertNotEqual(row.old_value, row.new_value)

    def test_rejected_change_leaves_no_entry(self):
        invoice = self._invoice(post=True)
        with self.assertRaises(UserError), self.env.cr.savepoint():
            misc = self.company_data['default_journal_misc']
            invoice.write({'partner_id': self.partner_b.id, 'journal_id': misc.id})
        self.assertFalse(self._rows(invoice).filtered(lambda r: r.field_name == 'journal_id'))

    def test_entries_are_immutable_and_tamper_evident(self):
        invoice = self._invoice()
        invoice.ref = 'X-1'
        row = self._rows(invoice)
        with self.assertRaises(UserError):
            row.sudo().write({'new_value': 'forged'})
        with self.assertRaises(UserError):
            row.sudo().unlink()
        self.env.cr.execute("UPDATE ncollection_invoice_header_audit SET new_value = 'forged' WHERE id = %s", [row.id])
        self.env.invalidate_all()
        self.assertEqual(row.nc_verify(), row.ids)

    def test_a_plain_user_cannot_read_the_trail(self):
        invoice = self._invoice()
        invoice.ref = 'X-2'
        self.assertFalse(self.Header.with_user(self.plain).has_access('read'))

    def test_the_audit_log_history_shows_the_header_changes(self):
        if 'ncollection.audit.service' not in self.env:
            self.skipTest('ncollection_audit is not installed')  # pragma: no cover
        invoice = self._invoice()
        invoice.write({'ref': 'H-9', 'invoice_date_due': fields.Date.to_date('2026-04-30')})
        history = self.env['ncollection.audit.service'].nc_audit_history('account.move', invoice.id)
        changes = [c for entry in history['headers'] for c in entry['changes']]
        self.assertIn('H-9', [c['new'] for c in changes])
        self.assertIn('2026-04-30', [c['new'] for c in changes])
        self.assertEqual(len(history['headers']), 1, 'one save = one entry')

    def test_no_auditlog_rule_copies_the_header_trail(self):
        """Regression (full CI): an OCA auditlog rule on this model read the invoice's display name in the middle of
        the invoice write that created the row and broke the ORM flush. The trail is its own, never copied."""
        if 'auditlog.rule' in self.env:
            rules = self.env['auditlog.rule'].sudo().with_context(active_test=False).search(
                [('model_id.model', '=', 'ncollection.invoice.header.audit')])
            self.assertFalse(rules)
        invoice = self._invoice()
        invoice.write({'ref': 'H-10'})
        invoice.action_post()
        self.assertEqual(invoice.state, 'posted')
