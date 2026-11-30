# -*- coding: utf-8 -*-
"""Balance smart button on invoices, bills, receipts and payments.

It opens THE partner Summary (``res.partner.action_nc_partner_summary``: the Customer / Supplier Statement engine,
the same one the Customers / Suppliers lists and the Reports menu use), preselected for:
  * the document's commercial partner (a contact person's company: the ledger is kept on it),
  * the document's own company (never another company: it must be one the user works in),
  * the side the document is on: customer documents -> receivable, supplier documents -> payable.
Requirement 05: the button also SHOWS that figure ("Balance 930.00 AED"): the partner's posted receivable (customer
documents) or payable (supplier documents) balance in the document's company, in company currency, signed as the
Summary's closing balance (debit - credit: a customer who owes is positive, a supplier we owe is negative). It is
read from the same source as the Customers / Suppliers lists (res.partner._compute_nc_financials, one grouped query),
never from this document's residual, a pending payment or a document currency. Not stored: recomputed on every read,
so it follows every posting, payment and reconciliation.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

CUSTOMER_MOVES = ('out_invoice', 'out_refund', 'out_receipt')
SUPPLIER_MOVES = ('in_invoice', 'in_refund', 'in_receipt')


def _open_balance(record, partner, company, scope):
    env = record.env
    if not env.user.has_group('account.group_account_readonly'):     # the button's groups=, mirrored (Rule 4)
        raise AccessError(env._("You are not allowed to see customer or supplier balances."))
    if not partner:
        raise UserError(env._("Choose a customer or supplier first."))
    if company not in env.user.company_ids:
        raise AccessError(env._("You do not work in the company of this document."))
    partner = partner.commercial_partner_id
    return partner.with_company(company).with_context(
        nc_partner_scope=scope, allowed_company_ids=[company.id] + [c for c in env.companies.ids if c != company.id]
    ).action_nc_partner_summary()


def _partner_balance(record, partner, company, scope):
    """(balance, currency) as the Summary closes it, or (0, company currency) without a partner."""
    currency = company.currency_id
    if not partner or not company:
        return 0.0, currency
    commercial = partner.commercial_partner_id.with_company(company).with_context(
        allowed_company_ids=[company.id])
    # the partner's balance is a non-stored compute cached on the partner: read it fresh, so a payment posted earlier
    # in the same transaction (or request) is always reflected
    commercial.invalidate_recordset(['nc_receivable_balance', 'nc_payable_balance'])
    if scope == 'payable':
        return -commercial.nc_payable_balance, currency
    return commercial.nc_receivable_balance, currency


class AccountMove(models.Model):
    _inherit = 'account.move'

    nc_partner_balance = fields.Monetary(
        string='Partner Balance', compute='_compute_nc_partner_balance',
        currency_field='nc_partner_balance_currency_id',
        groups='account.group_account_readonly',
        help="The partner's posted balance in this company (the Summary's closing balance), in company currency.")
    nc_partner_balance_currency_id = fields.Many2one('res.currency', compute='_compute_nc_partner_balance',
                                                     groups='account.group_account_readonly')

    @api.depends('partner_id', 'company_id', 'move_type')
    @api.depends_context('allowed_company_ids')
    def _compute_nc_partner_balance(self):
        for move in self:
            scope = 'payable' if move.move_type in SUPPLIER_MOVES else 'receivable'
            balance, currency = _partner_balance(
                move, move.partner_id if move.move_type != 'entry' else False, move.company_id, scope)
            move.nc_partner_balance = balance
            move.nc_partner_balance_currency_id = currency

    def action_nc_partner_balance(self):
        self.ensure_one()
        if self.move_type in CUSTOMER_MOVES:
            scope = 'receivable'
        elif self.move_type in SUPPLIER_MOVES:
            scope = 'payable'
        else:
            raise UserError(self.env._("A journal entry has no customer or supplier balance."))
        return _open_balance(self, self.partner_id, self.company_id, scope)


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    nc_partner_balance = fields.Monetary(
        string='Partner Balance', compute='_compute_nc_partner_balance',
        currency_field='nc_partner_balance_currency_id',
        groups='account.group_account_readonly',
        help="The partner's posted balance in this company (the Summary's closing balance), in company currency.")
    nc_partner_balance_currency_id = fields.Many2one('res.currency', compute='_compute_nc_partner_balance',
                                                     groups='account.group_account_readonly')

    @api.depends('partner_id', 'company_id', 'partner_type')
    @api.depends_context('allowed_company_ids')
    def _compute_nc_partner_balance(self):
        for pay in self:
            scope = 'payable' if pay.partner_type == 'supplier' else 'receivable'
            balance, currency = _partner_balance(pay, pay.partner_id, pay.company_id, scope)
            pay.nc_partner_balance = balance
            pay.nc_partner_balance_currency_id = currency

    def action_nc_partner_balance(self):
        self.ensure_one()
        scope = 'payable' if self.partner_type == 'supplier' else 'receivable'
        return _open_balance(self, self.partner_id, self.company_id, scope)
