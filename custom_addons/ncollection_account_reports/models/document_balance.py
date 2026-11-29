# -*- coding: utf-8 -*-
"""Balance smart button on invoices, bills, receipts and payments.

It opens THE partner Summary (``res.partner.action_nc_partner_summary``: the Customer / Supplier Statement engine,
the same one the Customers / Suppliers lists and the Reports menu use), preselected for:
  * the document's commercial partner (a contact person's company: the ledger is kept on it),
  * the document's own company (never another company: it must be one the user works in),
  * the side the document is on: customer documents -> receivable, supplier documents -> payable.
No balance is computed here: one engine, one figure.
"""
from odoo import models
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


class AccountMove(models.Model):
    _inherit = 'account.move'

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

    def action_nc_partner_balance(self):
        self.ensure_one()
        scope = 'payable' if self.partner_type == 'supplier' else 'receivable'
        return _open_balance(self, self.partner_id, self.company_id, scope)
