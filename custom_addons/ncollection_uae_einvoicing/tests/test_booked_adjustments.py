# -*- coding: utf-8 -*-
"""Freight and invoice discounts booked with the invoice's own Charges & Discounts are document level
in the XML too."""

from odoo.fields import Command
from odoo.tests import tagged

from .common import EInvoiceCase


@tagged('post_install', '-at_install')
class TestBookedAdjustments(EInvoiceCase):

    def setUp(self):
        super().setUp()
        if 'ncollection.invoice.adjustment' not in self.env:
            self.skipTest('needs ncollection_account_invoice_layout')

    def _with(self, *kinds):
        """An invoice of 2 x 100 with ``(name, direction, amount)`` booked as the invoice screen books them."""
        move = self._invoice(post=False)
        account = move.invoice_line_ids[:1].account_id
        for name, direction, amount in kinds:
            kind = self.env['ncollection.invoice.adjustment.type'].create({
                'name': name, 'kind': direction, 'tax_mode': 'fixed', 'value_mode': 'fixed', 'account_id': account.id,
                'tax_ids': [Command.set(self.tax_s.ids)], 'company_id': self.company.id})
            self.env['ncollection.invoice.adjustment'].create(
                {'move_id': move.id, 'type_id': kind.id, 'value': amount})
        move.action_post()
        return move

    def test_freight_and_discount_reconcile_with_the_books(self):
        move = self._with(('Freight', 'charge', 50.0), ('Loyalty discount', 'discount', 30.0))
        self.assertEqual((move.amount_untaxed, move.amount_tax, move.amount_total), (220.0, 11.0, 231.0))
        record = self._einvoice(move)
        record.action_prepare()
        self.assertEqual(record.local_state, 'ready', record.validation_ids.mapped('message'))
        toggles = {line.adjustment or 'item': line.reason for line in record.line_ids}
        self.assertEqual(toggles, {'item': False, 'charge': 'Freight', 'allowance': 'Loyalty discount'})
        record.action_generate_xml()
        xml = record.sudo().xml_attachment_id.raw.decode()
        for name, amount in (('AllowanceTotalAmount', '30.00'), ('ChargeTotalAmount', '50.00'),
                             ('TaxExclusiveAmount', '220.00'), ('PayableAmount', '231.00')):
            self.assertIn('<cbc:%s currencyID="AED">%s<' % (name, amount), xml)

    def test_the_person_decides_and_is_not_overruled(self):
        record = self._einvoice(self._with(('Freight', 'charge', 50.0)))
        record.action_prepare()
        charge = record.line_ids.filtered('adjustment')
        charge.write({'adjustment': False})
        record.action_prepare()
        self.assertFalse(record.line_ids.filtered('adjustment'))

    def test_a_money_discount_is_not_rounded_to_its_percentage(self):
        """100 off 3 x 1,000 is 2,900.00 in the books; from the shown 3.33% the e-invoice would say 2,900.10."""
        move = self._invoice(post=False)
        move.invoice_line_ids[:1].write({'quantity': 3.0, 'price_unit': 1000.0})
        move.invoice_line_ids[:1].write({'nc_discount_mode': 'amount', 'nc_discount_fixed': 100.0})
        move.action_post()
        self.assertEqual((move.amount_untaxed, move.amount_tax), (2900.0, 145.0))
        record = self._einvoice(move)
        record.action_prepare()
        self.assertEqual(record.local_state, 'ready', record.validation_ids.mapped('message'))
        record.action_generate_xml()
        self.assertIn('<cbc:LineExtensionAmount currencyID="AED">2900.00<',
                      record.sudo().xml_attachment_id.raw.decode())

    def test_the_reason_does_not_depend_on_who_prepares(self):
        self.env['res.lang']._activate_lang('ar_001')
        move = self._with(('Freight', 'charge', 50.0))
        move.nc_adjustment_ids.type_id.with_context(lang='ar_001').name = 'شحن'
        record = self._einvoice(move).with_context(lang='ar_001')
        record.action_prepare()
        self.assertEqual(record.line_ids.filtered('adjustment').reason, 'Freight')
