# -*- coding: utf-8 -*-
"""Cash basis for the statements: an invoice counts when, and as far as, it is paid.

The books are never touched. Two sources add up to a cash-basis balance:

* entries with no receivable or payable line, and everything in a bank or cash journal, on their own date;
* every other entry (invoices, bills, credit notes ...), on the date it was matched, in the proportion matched.

Each entry is taken whole or scaled whole, so what was balanced stays balanced.
"""
from odoo import fields, models
from odoo.tools import SQL

_TRADE = ('asset_receivable', 'liability_payable')


class NcReportCashBasis(models.AbstractModel):
    _name = 'ncollection.account.report.basis'
    _description = 'Accrual or Cash Basis'

    basis = fields.Selection([('accrual', 'Accrual'), ('cash', 'Cash')], default='accrual', required=True,
                             string='Basis', help="Cash: an invoice counts when it is paid, in the proportion paid.")

    def _nc_closing_balances(self):
        return self._nc_cash_balances(None) if self.basis == 'cash' else super()._nc_closing_balances()

    def _nc_period_balances(self):
        return self._nc_cash_balances(self.date_from) if self.basis == 'cash' else super()._nc_period_balances()

    def _nc_cash_balances(self, date_from):
        """``{account_id: cash-basis balance}`` up to ``date_to``, from ``date_from`` (None: since the beginning)."""
        self.ensure_one()
        Line = self.env['account.move.line']
        domain = self._nc_filter_domain()
        since = [('date', '>=', date_from)] if date_from else []
        out = {}
        trade = [('account_id.account_type', 'in', _TRADE)]
        own_date = domain + since + [('date', '<=', self.date_to), '|', ('journal_id.type', 'in', ('bank', 'cash')),
                                     ('move_id.line_ids', 'not any', trade)]
        for account, balance in Line._read_group(own_date, ['account_id'], ['balance:sum']):
            if account:
                out[account.id] = balance
        matched = Line._search(domain + [('journal_id.type', 'not in', ('bank', 'cash')),
                                         ('move_id.line_ids', 'any', trade)])
        self.env.flush_all()
        window = SQL("p.max_date <= %s", self.date_to)
        if date_from:
            window = SQL("%s AND p.max_date >= %s", window, date_from)
        self.env.cr.execute(SQL("""
            WITH owed AS (
                SELECT l.move_id, SUM(ABS(l.balance)) AS total
                  FROM account_move_line l JOIN account_account a ON a.id = l.account_id
                 WHERE a.account_type IN %(trade)s AND l.company_id = %(company)s
                 GROUP BY l.move_id),
            paid AS (
                SELECT l.move_id, SUM(p.amount) AS amount
                  FROM account_partial_reconcile p
                  JOIN account_move_line l ON l.id IN (p.debit_move_id, p.credit_move_id)
                  JOIN account_account a ON a.id = l.account_id
                 WHERE a.account_type IN %(trade)s AND l.company_id = %(company)s AND %(window)s
                 GROUP BY l.move_id)
            SELECT l.account_id, SUM(l.balance * paid.amount / owed.total)
              FROM account_move_line l
              JOIN paid ON paid.move_id = l.move_id
              JOIN owed ON owed.move_id = l.move_id AND owed.total != 0
             WHERE l.id IN %(lines)s
             GROUP BY l.account_id
        """, trade=_TRADE, company=self.company_id.id, window=window, lines=matched.subselect()))
        rounding = self.company_id.currency_id.round
        for account_id, balance in self.env.cr.fetchall():
            if account_id:
                out[account_id] = out.get(account_id, 0.0) + float(balance or 0.0)
        return {account_id: rounding(balance) for account_id, balance in out.items()}
