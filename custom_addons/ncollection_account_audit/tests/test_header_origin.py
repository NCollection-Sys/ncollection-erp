# -*- coding: utf-8 -*-
"""QA-C (release twelve): the header audit tells what the USER changed apart from what Odoo filled itself while
posting (number, dates, references) or recomputed after another edit; every row is kept and verifies."""
from odoo.tests import tagged
from odoo.addons.account.tests.common import AccountTestInvoicingCommon

HEADER = 'ncollection.invoice.header.audit'


@tagged('post_install', '-at_install')
class TestHeaderOrigin(AccountTestInvoicingCommon):

    def _rows(self, invoice, origin=None):
        domain = [('res_id', '=', invoice.id)] + ([('origin', '=', origin)] if origin else [])
        return self.env[HEADER].search(domain, order='id')

    def test_user_edit_posting_and_recompute_are_told_apart(self):
        invoice = self.init_invoice('out_invoice', amounts=[100.0], invoice_date='2026-03-01')
        invoice.write({'ref': 'QA-C'})
        user_rows = self._rows(invoice, 'user')
        self.assertEqual(user_rows.mapped('field_name'), ['ref'], 'the field the user saved, and only it')
        before = self._rows(invoice)
        invoice.action_post()
        posted = self._rows(invoice) - before
        self.assertTrue(posted, 'posting fills the number: recorded')
        self.assertEqual(set(posted.mapped('origin')), {'posting'}, 'nothing filled on Confirm is a user edit')
        self.assertFalse(self._rows(invoice).nc_verify(), 'every row, origin included, verifies')

    def test_a_date_confirm_fills_is_not_a_user_edit(self):
        """Seen in the browser: an invoice confirmed with no date got 'Invoice Date' labelled User Edited, because
        Odoo's _post fills it through write()."""
        invoice = self.init_invoice('out_invoice', amounts=[100.0])
        invoice.invoice_date = False
        before = self._rows(invoice)
        invoice.action_post()
        filled = (self._rows(invoice) - before).filtered(lambda r: r.field_name == 'invoice_date')
        self.assertTrue(filled, 'Confirm filled the invoice date: recorded')
        self.assertEqual(set(filled.mapped('origin')), {'posting'})

    def test_a_recomputed_field_is_the_systems_not_the_users(self):
        invoice = self.init_invoice('out_invoice', amounts=[100.0], invoice_date='2026-03-01')
        term = self.env.ref('account.account_payment_term_30days')
        invoice.write({'invoice_payment_term_id': term.id})
        rows = self._rows(invoice)
        self.assertEqual(rows.filtered(lambda r: r.field_name == 'invoice_payment_term_id').origin, 'user')
        for row in rows.filtered(lambda r: r.field_name == 'invoice_date_due'):
            self.assertEqual(row.origin, 'system', 'the due date follows the payment term: Odoo changed it')

    def test_the_origin_is_covered_by_the_digest(self):
        invoice = self.init_invoice('out_invoice', amounts=[100.0], invoice_date='2026-03-01')
        invoice.write({'ref': 'QA-C3'})
        row = self._rows(invoice, 'user')
        self.env.cr.execute("UPDATE ncollection_invoice_header_audit SET origin = 'posting' WHERE id = %s", [row.id])
        self.env.invalidate_all()
        self.assertEqual(row.nc_verify(), row.ids, 'relabelling a user edit as the system is caught')
