# -*- coding: utf-8 -*-
"""Requirements 04 / 13 / 15: the TRANSACTION TYPE and the DESCRIPTION of a financial record, resolved ONCE.

Every register, transaction list and report row that shows these two columns reads them from here, so a Customer
Receipt is called the same everywhere and its description is the same text everywhere.

TRANSACTION TYPE - from the source document and its accounting relationship, never from the sign of an amount:
  journal entry of a payment (``origin_payment_id``) ........ by the payment: Internal Transfer (NCollection transfer
                                                               or Odoo's own), else payment_type x partner_type:
                                                               inbound customer  = Customer Receipt
                                                               outbound customer = Customer Payment (money paid back)
                                                               outbound supplier = Supplier Payment
                                                               inbound supplier  = Vendor Receipt / Refund
  entry of a bank / cash statement line ...................... Bank Transaction
  out_invoice / out_refund ................................... Sales Invoice / Credit Note
  in_invoice (with a debit origin: Debit Note) / in_refund .... Vendor Bill / Vendor Credit Note
  out_invoice with a debit origin (account_debit_note) ........ Debit Note
  out_receipt / in_receipt ................................... Sales Receipt / Purchase Receipt
  anything else .............................................. Journal Entry

DESCRIPTION - the business text the source document carries, in this explicit order (the first non-empty wins; an
invoice number or a technical reference is never substituted when a real description exists):
  payment ........ its Memo
  bank line ...... its Label (payment_ref), then the line's notes
  invoice / bill / credit note / receipt: the descriptions of its product lines (the same document: joined with
                   "; " in line order, duplicates once), then its Reference
  journal entry .. its Reference, then the labels of its lines (joined, duplicates once)
  journal item ... its own Label when it says something other than the entry's number, else its entry's description
Plain text, complete (never truncated here - the screens wrap it, Requirement 13). Read-only, never stored: it is
always the source's CURRENT text (the Audit Log keeps its own historical snapshot, Requirement 15).
"""
from odoo import api, fields, models
from odoo.tools import html2plaintext

TRANSACTION_TYPES = [
    ('sales_invoice', 'Sales Invoice'),
    ('credit_note', 'Credit Note'),
    ('debit_note', 'Debit Note'),
    ('vendor_bill', 'Supplier Bill'),
    ('vendor_credit_note', 'Supplier Credit Note'),
    ('sales_receipt', 'Sales Receipt'),
    ('purchase_receipt', 'Purchase Receipt'),
    ('customer_receipt', 'Customer Receipt'),
    ('customer_payment', 'Customer Payment'),
    ('supplier_payment', 'Supplier Payment'),
    ('vendor_refund', 'Supplier Receipt / Refund'),
    ('internal_transfer', 'Internal Transfer'),
    ('bank_transaction', 'Bank Transaction'),
    ('journal_entry', 'Journal Entry'),
]
MOVE_TYPES = {
    'out_invoice': 'sales_invoice', 'out_refund': 'credit_note', 'in_invoice': 'vendor_bill',
    'in_refund': 'vendor_credit_note', 'out_receipt': 'sales_receipt', 'in_receipt': 'purchase_receipt',
}


def payment_type_key(payment):
    if not payment:
        return False
    if (('nc_operation' in payment._fields and payment.nc_operation == 'transfer')
            or ('nc_transfer_id' in payment._fields and payment.nc_transfer_id)
            or ('is_internal_transfer' in payment._fields and payment.is_internal_transfer)):
        return 'internal_transfer'
    if payment.partner_type == 'supplier':
        return 'supplier_payment' if payment.payment_type == 'outbound' else 'vendor_refund'
    return 'customer_receipt' if payment.payment_type == 'inbound' else 'customer_payment'


def _join(texts):
    seen, out = set(), []
    for text in texts:
        text = (text or '').strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return '; '.join(out)


def _plain(html):
    return html2plaintext(html).strip() if html else ''


def move_type_key(move):
    if not move:
        return False
    if move.origin_payment_id:
        return payment_type_key(move.origin_payment_id)
    if move.statement_line_id:
        return 'bank_transaction'
    if 'debit_origin_id' in move._fields and move.debit_origin_id and move.move_type in ('out_invoice', 'in_invoice'):
        return 'debit_note'
    return MOVE_TYPES.get(move.move_type, 'journal_entry')


def move_description(move):
    if not move:
        return ''
    if move.origin_payment_id:
        return (move.origin_payment_id.memo or '').strip()
    if move.statement_line_id:
        line = move.statement_line_id
        return _join([line.payment_ref, _plain(line.narration) if 'narration' in line._fields else ''])
    if move.move_type in MOVE_TYPES:
        products = move.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
        return _join(products.mapped('name')) or (move.ref or '').strip()
    return (move.ref or '').strip() or _join(move.line_ids.mapped('name'))


def line_description(line):
    own = (line.name or '').strip()
    if own and own != (line.move_id.name or ''):
        return own
    return move_description(line.move_id)


class AccountMove(models.Model):
    _inherit = 'account.move'

    nc_transaction_type = fields.Selection(TRANSACTION_TYPES, string='Transaction Type',
                                           compute='_compute_nc_descriptor')
    nc_description = fields.Text(string='Description', compute='_compute_nc_descriptor',
                                 search='_search_nc_description')

    @api.depends('move_type', 'origin_payment_id.memo', 'origin_payment_id.payment_type',
                 'origin_payment_id.partner_type', 'statement_line_id.payment_ref', 'ref',
                 'invoice_line_ids.name', 'invoice_line_ids.display_type', 'line_ids.name')
    def _compute_nc_descriptor(self):
        for move in self:
            move.nc_transaction_type = move_type_key(move)
            move.nc_description = move_description(move)

    def _search_nc_description(self, operator, value):
        if operator not in ('ilike', 'not ilike', '=like', 'like'):
            raise NotImplementedError(operator)
        positive = ['|', '|', '|', ('ref', 'ilike', value), ('invoice_line_ids.name', 'ilike', value),
                    ('origin_payment_id.memo', 'ilike', value), ('statement_line_id.payment_ref', 'ilike', value)]
        return positive if operator in ('ilike', '=like', 'like') else ['!'] + positive


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    nc_transaction_type = fields.Selection(TRANSACTION_TYPES, string='Transaction Type',
                                           compute='_compute_nc_descriptor')
    nc_description = fields.Text(string='Description', compute='_compute_nc_descriptor',
                                 search='_search_nc_description')

    @api.depends('name', 'move_id.move_type', 'move_id.origin_payment_id', 'move_id.statement_line_id',
                 'move_id.ref')
    def _compute_nc_descriptor(self):
        for line in self:
            line.nc_transaction_type = move_type_key(line.move_id)
            line.nc_description = line_description(line)

    def _search_nc_description(self, operator, value):
        if operator not in ('ilike', 'not ilike', '=like', 'like'):
            raise NotImplementedError(operator)
        positive = ['|', '|', ('name', 'ilike', value), ('move_id.ref', 'ilike', value),
                    ('move_id.origin_payment_id.memo', 'ilike', value)]
        return positive if operator in ('ilike', '=like', 'like') else ['!'] + positive


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    nc_transaction_type = fields.Selection(TRANSACTION_TYPES, string='Transaction Type',
                                           compute='_compute_nc_descriptor')
    nc_description = fields.Text(string='Description', compute='_compute_nc_descriptor')

    @api.depends('payment_type', 'partner_type', 'memo')
    def _compute_nc_descriptor(self):
        for pay in self:
            pay.nc_transaction_type = payment_type_key(pay)
            pay.nc_description = (pay.memo or '').strip()


class AccountBankStatementLine(models.Model):
    _inherit = 'account.bank.statement.line'

    nc_transaction_type = fields.Selection(TRANSACTION_TYPES, string='Transaction Type',
                                           compute='_compute_nc_descriptor')
    nc_description = fields.Text(string='Description', compute='_compute_nc_descriptor')

    @api.depends('payment_ref', 'move_id.ref')
    def _compute_nc_descriptor(self):
        for line in self:
            line.nc_transaction_type = 'bank_transaction'
            line.nc_description = move_description(line.move_id) if line.move_id else (line.payment_ref or '')
