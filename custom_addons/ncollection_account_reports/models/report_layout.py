# -*- coding: utf-8 -*-
"""The presentation of a report's rows, shared by the screen, the PDF and the XLSX.

``_nc_compute_lines`` stays the accounting: nothing here adds, drops or changes a figure it returned. This layer says
how a row READS: a section heading carries its section's total instead of a zero, a total and the final total are
marked as such, an amount below zero is written in brackets, a column is named by the period it covers, and a second
or third comparison period sits beside the first one.
"""
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.tools.misc import format_date, formatLang

_NUMERIC = ('monetary', 'percent')
# Account classes of the Trial Balance, in statement order: (key, account types).
_CLASSES = (
    ('asset', ('asset_receivable', 'asset_cash', 'asset_current', 'asset_non_current', 'asset_prepayments',
               'asset_fixed')),
    ('liability', ('liability_payable', 'liability_credit_card', 'liability_current', 'liability_non_current')),
    ('equity', ('equity', 'equity_unaffected')),
    ('income', ('income', 'income_other')),
    ('cost', ('expense_direct_cost',)),
    ('expense', ('expense', 'expense_other', 'expense_depreciation')),
    ('off_balance', ('off_balance',)),
)
UNIT_FACTORS = {'decimals': 1.0, 'units': 1.0, 'thousands': 1000.0, 'millions': 1000000.0}


class NcReportLayout(models.AbstractModel):
    _inherit = 'ncollection.account.report'

    amount_unit = fields.Selection(
        [('decimals', 'With decimals'), ('units', 'Whole amounts'), ('thousands', 'In thousands'),
         ('millions', 'In millions')],
        default='decimals', required=True, string='Amounts',
        help="How amounts are written on the screen and on paper. The figures themselves do not change.")

    # ------------------------------------------------------------------ amounts
    def _nc_unit(self):
        """``(factor, decimals)`` of the chosen amount unit."""
        unit = self.amount_unit or 'decimals'
        digits = self.company_id.currency_id.decimal_places if unit == 'decimals' else (2 if unit == 'millions' else 0)
        return UNIT_FACTORS[unit], digits

    def _nc_format_amount(self, value):
        """An amount as every report writes it: the user's separators, brackets below zero, never "-0.00"."""
        factor, digits = self._nc_unit()
        value = round((value or 0.0) / factor, digits) or 0.0
        text = formatLang(self.env, abs(value), digits=digits)
        return '(%s)' % text if value < 0 else text

    def _nc_currency_note(self):
        """The currency, stated once above the table."""
        name = self.company_id.currency_id.name
        return {
            'thousands': self.env._("Amounts in thousands of %s", name),
            'millions': self.env._("Amounts in millions of %s", name),
        }.get(self.amount_unit, self.env._("Amounts in %s", name))

    # ------------------------------------------------------------------ periods
    def _nc_period_label(self, date_from, date_to):
        """A period's name: 2026, Q2 2026, May 2026, or its two dates."""
        env = self.env
        if date_from.day == 1 and date_to + relativedelta(days=1) == (date_to + relativedelta(days=1)).replace(day=1):
            months = (date_to.year - date_from.year) * 12 + date_to.month - date_from.month + 1
            if months == 1:
                return format_date(env, date_from, date_format='MMMM y')
            if months == 3 and date_from.month % 3 == 1:
                return env._("Q%(quarter)s %(year)s", quarter=(date_from.month + 2) // 3, year=date_from.year)
            if months == 12 and date_from.month == 1:
                return str(date_from.year)
        return '%s – %s' % (format_date(env, date_from), format_date(env, date_to))

    # ------------------------------------------------------------------ rows
    def _nc_heading_totals(self):
        """``{heading key: key of the row whose figures the heading shows}``. A report names its own."""
        return {}

    def _nc_grand_keys(self):
        """Keys of the rows that close the statement (drawn with the double rule)."""
        return ()

    def _nc_cost_keys(self):
        """Keys of the rows that are better when they are smaller (their accounts follow them)."""
        return ('cogs', 'operating_expenses', 'section_cost_of_sales', 'section_operating_expenses', 'expenses',
                'current_liabilities', 'long_term_liabilities', 'liabilities', 'payables')

    def _nc_display_lines(self, rows):
        """The rows as they are read, each with its ``style``: section | total | grand | group | '' (a plain line).

        A heading never shows an invented zero: it shows its section's total when the report names one, else nothing.
        Rows of a ledger (opening, movements) pass through untouched."""
        rows = [dict(row) for row in rows]
        if not rows or any('is_initial' in row for row in rows):
            return rows
        rows = self._nc_arrange_rows(rows)
        numeric = [c['key'] for c in self._nc_columns() if c.get('type') in _NUMERIC]
        by_key = {row['key']: row for row in rows if row.get('key')}
        totals, grands = self._nc_heading_totals(), self._nc_grand_keys()
        nested = any(row.get('level') for row in rows)
        top = [i for i, row in enumerate(rows) if not row.get('level')]
        for i, row in enumerate(rows):
            level = row.get('level') or 0
            style = 'group' if str(row.get('key') or '').startswith('group_') else ''
            if nested and not level:
                below = i + 1 < len(rows) and (rows[i + 1].get('level') or 0) > 0
                if below and not any(row.get(key) for key in numeric):
                    style = 'section'
                    source = by_key.get(totals.get(row.get('key')))
                    for key in numeric:
                        row[key] = source.get(key) if source else None
                    row['heading'] = True
                    # its total closes the section below it: an open section does not say the figure twice
                    row['totalled'] = bool(source and not source.get('level'))
                elif row.get('key') in grands or (not grands and i == top[-1] and len(rows) > 1):
                    style = 'grand'
                else:
                    style = 'total'
            row['style'] = style
            row['trend'] = -1 if row.get('key') in self._nc_cost_keys() or (
                (not row.get('key') or style == 'group') and i and rows[i - 1].get('trend') == -1) else 1
        return self._nc_close_groups(rows, numeric) if nested else rows

    def _nc_arrange_rows(self, rows):
        """A report may set its rows under further headings here; the figures stay the ones it was given."""
        return rows

    def _nc_close_groups(self, rows, numeric):
        """A "Total ..." line under every group of more than one line, carrying the group's own figure. It is one level
        deeper than its group, so folding the group hides it."""
        out, open_groups = [], []

        def close(level):
            while open_groups and open_groups[-1][0]['level'] >= level:
                group, count = open_groups.pop()
                if count > 1:
                    group['totalled'] = True
                    out.append(dict({key: group.get(key) for key in numeric}, key='', style='subtotal',
                                    label=self.env._("Total %s", group['label']), account_id=False,
                                    level=group['level'] + 1, trend=group['trend'], closes=group.get('key') or ''))

        for i, row in enumerate(rows):
            level = row.get('level') or 0
            close(level)
            if open_groups and level == open_groups[-1][0]['level'] + 1:
                open_groups[-1][1] += 1
            out.append(row)
            if level and i + 1 < len(rows) and (rows[i + 1].get('level') or 0) > level:
                open_groups.append([row, 0])
        close(1)
        return out

    # ------------------------------------------------------------ Trial Balance: two columns per balance, by class
    def _nc_trial_columns(self):
        _ = self.env._
        opening, closing = _("Opening balance"), _("Closing balance")
        period = self._nc_period_label(self.date_from, self.date_to)
        out = [{'key': 'label', 'label': _("Account"), 'type': 'char'}]
        for group, debit, credit in ((opening, 'opening_debit', 'opening_credit'), (period, 'debit', 'credit'),
                                     (closing, 'closing_debit', 'closing_credit')):
            out += [{'key': debit, 'label': _("Debit"), 'type': 'monetary', 'group': group},
                    {'key': credit, 'label': _("Credit"), 'type': 'monetary', 'group': group}]
        return out

    def _nc_class_names(self):
        _ = self.env._
        return {'asset': _("Assets"), 'liability': _("Liabilities"), 'equity': _("Equity"), 'income': _("Income"),
                'cost': _("Cost of revenue"), 'expense': _("Expenses"), 'off_balance': _("Off balance sheet")}

    def _nc_trial_display(self, rows, by_class=True):
        """Each account's opening and closing split into Debit and Credit, under its account class with a subtotal.
        The Total adds the columns up, so its two opening figures (and its two closing ones) are equal when the books
        balance."""
        split = ('opening_debit', 'opening_credit', 'debit', 'credit', 'closing_debit', 'closing_credit')
        rounding = self.company_id.currency_id.round

        def both(row):
            for name in ('opening', 'closing'):
                value = rounding(row.get('%s_balance' % name) or 0.0)
                row['%s_debit' % name] = max(value, 0.0)
                row['%s_credit' % name] = max(-value, 0.0)
            return row

        rows = [both(dict(row)) for row in rows]
        accounts = [row for row in rows if row.get('account_id')]
        out = []
        for row in rows:
            row['style'] = 'grand' if not row.get('level') else ('' if row.get('account_id') else 'group')
            if row['style'] == 'grand':
                row.update({key: sum(r[key] for r in accounts) for key in split})
        if not by_class:
            return rows
        names = self._nc_class_names()
        types = {a.id: a.account_type for a in self.env['account.account'].browse(
            [row['account_id'] for row in accounts])}
        for key, account_types in _CLASSES:
            members = [row for row in accounts if types.get(row['account_id']) in account_types]
            if not members:
                continue
            head = {'label': names[key], 'account_id': False, 'key': 'class_%s' % key, 'level': 1, 'style': 'group'}
            head.update({name: sum(row.get(name) or 0.0 for row in members)
                         for name in split + ('opening_balance', 'closing_balance', 'balance')})
            out.append(head)
            out += [dict(row, level=2) for row in members]
        return out + [row for row in rows if not row.get('account_id')]

    # ------------------------------------------------------------------ what else the reader should know
    def _nc_unposted_domain(self):
        return [('company_id', '=', self.company_id.id), ('state', '=', 'draft'), ('date', '<=', self.date_to),
                ('line_ids', '!=', False)]

    def _nc_has_unposted(self):
        """Draft entries dated in or before the period: the report leaves them out unless they are asked for."""
        return bool(self.date_to and self.env['account.move'].has_access('read')
                    and self.env['account.move'].search_count(self._nc_unposted_domain(), limit=1))

    @api.model
    def _nc_note_key(self, row):
        """What a note is attached to: the account, the partner or the named row - the same in every run."""
        for name in ('account_id', 'partner_id', 'tax_id'):
            if row.get(name):
                return '%s:%s' % (name, row[name])
        return 'key:%s' % row['key'] if row.get('key') else ''

    def _nc_notes(self, rows):
        """``{note key: (number, text)}`` in the order the rows are read."""
        notes = {n.line_key: n for n in self.env['ncollection.report.note'].search(
            [('company_id', '=', self.company_id.id), ('report_model', '=', self._name)])}
        out = {}
        for row in rows if notes else ():
            key = self._nc_note_key(row)
            if key in notes and key not in out:
                out[key] = (len(out) + 1, notes[key].text)
        return out


class NcReportNote(models.Model):
    _name = 'ncollection.report.note'
    _description = 'Report Line Note'
    _order = 'id'

    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company,
                                 ondelete='cascade')
    report_model = fields.Char(required=True, index=True)
    line_key = fields.Char(required=True)
    text = fields.Text(required=True)

    _line_uniq = models.Constraint('unique(company_id, report_model, line_key)', 'This line already has a note.')
