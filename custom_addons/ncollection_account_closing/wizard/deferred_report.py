# -*- coding: utf-8 -*-
"""Deferred Expenses / Deferred Revenue: what each document still has to give to the months after the period.

    Total      = the line's amount on its income or expense account
    Before     = recognised before the period        This period = recognised inside it
    Not yet    = still waiting on the deferred account at the end of the period

read from the deferral entries themselves, so it always agrees with the ledger."""
from odoo import models


class NcDeferredBase(models.AbstractModel):
    _name = 'ncollection.account.report.deferred.base'
    _inherit = ['ncollection.account.report']
    _description = 'Deferred report'

    _nc_sale = False

    def _nc_supports_comparison(self):
        return False

    def _nc_columns(self):
        amount = {'type': 'monetary'}
        return [{'key': 'label', 'label': self.env._("Document"), 'type': 'char'},
                dict(amount, key='debit', label=self.env._("Total")),
                dict(amount, key='opening_balance', label=self.env._("Before")),
                dict(amount, key='balance', label=self.env._("This Period")),
                dict(amount, key='closing_balance', label=self.env._("Not Yet"))]

    def _nc_list_view_ref(self):
        return 'ncollection_account_closing.view_report_line_deferred_list'

    def _nc_report_action_ref(self):
        return 'ncollection_account_closing.action_report_deferred_revenue' if self._nc_sale \
            else 'ncollection_account_closing.action_report_deferred_expense'

    def _nc_compute_lines(self):
        self.ensure_one()
        sale = self._nc_sale
        types = ('out_invoice', 'out_refund', 'out_receipt') if sale else ('in_invoice', 'in_refund', 'in_receipt')
        sign = -1 if sale else 1
        states = ('posted',) if self.target_move == 'posted' else ('posted', 'draft')
        origins = self.env['account.move'].search([
            ('company_id', '=', self.company_id.id), ('move_type', 'in', types), ('date', '<=', self.date_to),
            ('nc_deferral_ids', '!=', False), ('state', '=', 'posted')], order='date, name')
        rows, totals, is_zero = [], [0.0] * 4, self.company_id.currency_id.is_zero
        for origin in origins:
            items = origin.nc_deferral_ids.filtered(lambda m: m.state != 'cancel').line_ids.filtered(
                lambda li: li.account_id.internal_group in ('income', 'expense'))
            # the first entry takes the whole line off its account; the others give the months back
            total = -sign * sum(items.filtered(lambda li: li.move_id.nc_deferral_first).mapped('balance'))
            shares = items.filtered(lambda li: not li.move_id.nc_deferral_first)
            before = sign * sum(shares.filtered(
                lambda li: li.date < self.date_from and li.parent_state in states).mapped('balance'))
            period = sign * sum(shares.filtered(
                lambda li: self.date_from <= li.date <= self.date_to and li.parent_state in states).mapped('balance'))
            figures = (total, before, period, total - before - period)
            if not is_zero(before) and is_zero(period) and is_zero(figures[3]):
                continue        # finished before the period
            totals = [a + b for a, b in zip(totals, figures)]
            rows.append(dict(zip(('debit', 'opening_balance', 'balance', 'closing_balance'), figures),
                             label=f"{origin.name} · {origin.commercial_partner_id.name or ''}".rstrip(' ·'), level=1))
        if rows:
            rows.append(dict(zip(('debit', 'opening_balance', 'balance', 'closing_balance'), totals),
                             label=self.env._("TOTAL"), level=0))
        return rows


class NcDeferredExpense(models.TransientModel):
    _name = 'ncollection.account.report.deferred.expense'
    _inherit = ['ncollection.account.report.deferred.base']
    _description = 'Deferred Expenses'

    def _nc_report_title(self):
        return self.env._("Deferred Expenses")


class NcDeferredRevenue(models.TransientModel):
    _name = 'ncollection.account.report.deferred.revenue'
    _inherit = ['ncollection.account.report.deferred.base']
    _description = 'Deferred Revenue'

    _nc_sale = True

    def _nc_report_title(self):
        return self.env._("Deferred Revenue")
