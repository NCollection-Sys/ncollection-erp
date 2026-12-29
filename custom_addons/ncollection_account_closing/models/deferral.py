# -*- coding: utf-8 -*-
"""Deferred revenue and expenses.

An invoice or bill line may say which period it covers (Start Date, End Date). Posting the document then books, with
ordinary journal entries in the deferral journal:

  1. on the document's date, the line leaves its income / expense account and waits on the deferred account;
  2. at the end of every month of the period, that month's share goes back to the income / expense account.

The shares add up to the line to the last cent (the last month takes the rounding). Entries of the future are created
now and posted by Odoo's own automatic posting on their date. Resetting the document to draft removes them, or reverses
the ones Odoo no longer allows to be removed. A line that belongs to the document's own month needs nothing."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

_SALE = ('out_invoice', 'out_refund', 'out_receipt')
_PURCHASE = ('in_invoice', 'in_refund', 'in_receipt')
_INCOME = ('income', 'income_other')
_EXPENSE = ('expense', 'expense_other', 'expense_depreciation', 'expense_direct_cost')


def month_end(day):
    return day + relativedelta(day=31)


def deferral_shares(amount, start, end, method, rounding):
    """[(month end, amount)] of a period, one per calendar month, adding up to ``amount`` exactly."""
    months, first = [], start
    while first <= end:
        last = min(month_end(first), end)
        days = (last - first).days + 1
        whole = month_end(first).day
        weight = {'day': days, 'full_months': 1.0}.get(method, days / whole)
        months.append((month_end(first), weight))
        first = month_end(first) + timedelta(days=1)
    total, out, left = sum(w for _d, w in months), [], amount
    for i, (day, weight) in enumerate(months):
        share = left if i == len(months) - 1 else rounding(amount * weight / total)
        left -= share
        out.append((day, rounding(share)))
    return out


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    nc_deferred_start_date = fields.Date(
        string='Start Date', copy=True, help="First day of the period this line covers.")
    nc_deferred_end_date = fields.Date(
        string='End Date', copy=True, help="Last day of the period this line covers.")

    def _nc_can_defer(self):
        self.ensure_one()
        kinds = _INCOME if self.move_id.move_type in _SALE else _EXPENSE if self.move_id.move_type in _PURCHASE else ()
        return self.display_type == 'product' and self.account_id.account_type in kinds

    @api.constrains('nc_deferred_start_date', 'nc_deferred_end_date', 'account_id')
    def _check_nc_deferred_dates(self):
        for line in self:
            start, end = line.nc_deferred_start_date, line.nc_deferred_end_date
            if not start and not end:
                continue
            if bool(start) != bool(end):
                raise ValidationError(self.env._("“%s”: enter both the start and the end date of the period.",
                                                 line.name or line.account_id.display_name))
            if end < start:
                raise ValidationError(self.env._("“%s”: the period ends before it starts.",
                                                 line.name or line.account_id.display_name))

    @api.onchange('nc_deferred_end_date')
    def _onchange_nc_deferred_end_date(self):
        if self.nc_deferred_end_date and not self.nc_deferred_start_date:
            self.nc_deferred_start_date = self.move_id.invoice_date or fields.Date.context_today(self)


class AccountMove(models.Model):
    _inherit = 'account.move'

    nc_deferral_origin_id = fields.Many2one(
        'account.move', string='Deferred Document', copy=False, index='btree_not_null', readonly=True,
        ondelete='restrict')
    nc_deferral_first = fields.Boolean(readonly=True, copy=False)       # the entry that takes the line off its account
    nc_deferral_ids = fields.One2many('account.move', 'nc_deferral_origin_id', string='Deferral Entries')
    nc_deferral_count = fields.Integer(compute='_compute_nc_deferral_count')

    @api.depends('nc_deferral_ids')
    def _compute_nc_deferral_count(self):
        for move in self:
            move.nc_deferral_count = len(move.nc_deferral_ids)

    def _post(self, soft=True):
        posted = super()._post(soft)
        for move in posted.filtered(lambda m: m.is_invoice(include_receipts=True)):
            move._nc_create_deferrals()
        return posted

    def button_draft(self):
        self._nc_remove_deferrals()
        return super().button_draft()

    def button_cancel(self):
        self._nc_remove_deferrals()
        return super().button_cancel()

    def _nc_remove_deferrals(self):
        entries = self.sudo().nc_deferral_ids.filtered(lambda m: m.state != 'cancel' and not m.reversal_move_ids)
        if entries:
            entries.nc_deferral_origin_id = False       # the document may be deleted once it is a draft
            entries.with_context(force_delete=True)._unlink_or_reverse()

    def _nc_deferral_setup(self, sale):
        company = self.company_id
        account = company.nc_deferred_revenue_account_id if sale else company.nc_deferred_expense_account_id
        journal = company.nc_deferred_journal_id
        if not account or not journal:
            raise UserError(self.env._(
                "A line covers a period, but the %s account or the deferral journal is not set. An Accounting "
                "Administrator sets them in Accounting > Configuration > Deferrals.",
                self.env._("deferred revenue") if sale else self.env._("deferred expense")))
        return account, journal

    def _nc_create_deferrals(self):
        self.ensure_one()
        lines = self.invoice_line_ids.filtered(
            lambda li: li.nc_deferred_start_date and li.nc_deferred_end_date and li._nc_can_defer() and li.balance)
        lines = lines.filtered(lambda li: not (
            month_end(li.nc_deferred_start_date) == month_end(li.nc_deferred_end_date) == month_end(self.date)))
        if not lines or self.nc_deferral_ids:
            return
        deferred, journal = self._nc_deferral_setup(self.move_type in _SALE)
        rounding = self.company_currency_id.round
        vals_list = []
        for line in lines:
            shares = deferral_shares(line.balance, line.nc_deferred_start_date, line.nc_deferred_end_date,
                                     self.company_id.nc_deferred_method, rounding)
            vals_list.append(dict(self._nc_deferral_vals(line, journal, deferred, self.date, -line.balance),
                                  nc_deferral_first=True))
            for day, amount in shares:
                if amount:
                    # a month before the document itself is recognised on the document's date
                    vals_list.append(self._nc_deferral_vals(line, journal, deferred, max(day, self.date), amount))
        # Whoever may post the invoice gets its deferrals: the entries follow from it, they are not a separate right.
        entries = self.env['account.move'].sudo().with_company(self.company_id).create(vals_list)
        entries._post(soft=True)

    def _nc_deferral_vals(self, line, journal, deferred, day, amount):
        label = self.env._("Deferral of %(document)s: %(line)s", document=self.name,
                           line=line.name or line.account_id.name)
        side = {'debit': max(amount, 0.0), 'credit': max(-amount, 0.0)}
        other = {'debit': side['credit'], 'credit': side['debit']}
        return {
            'move_type': 'entry', 'journal_id': journal.id, 'date': day, 'ref': label,
            'company_id': self.company_id.id, 'partner_id': self.commercial_partner_id.id,
            'nc_deferral_origin_id': self.id,
            'auto_post': 'at_date' if day > fields.Date.context_today(self) else 'no',
            'line_ids': [
                Command.create(dict(side, name=label, account_id=line.account_id.id, partner_id=line.partner_id.id,
                                    analytic_distribution=line.analytic_distribution)),
                Command.create(dict(other, name=label, account_id=deferred.id, partner_id=line.partner_id.id)),
            ]}

    def action_nc_open_deferrals(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Deferral Entries"), 'res_model': 'account.move',
            'view_mode': 'list,form', 'views': [(self.env.ref('account.view_move_tree').id, 'list'), (False, 'form')],
            'domain': [('nc_deferral_origin_id', '=', self.id)], 'context': {'create': False}}
