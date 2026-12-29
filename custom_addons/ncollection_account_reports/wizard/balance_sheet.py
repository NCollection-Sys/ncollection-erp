# -*- coding: utf-8 -*-
"""F2-T03: Native Balance Sheet.

The financial position as of a date (FPA §Balance Sheet): Assets, Liabilities,
Equity, with optional comparison columns. Built on the F2-T01 engine + the
F2-T03 comparison mixin — this module only READS ``account.move.line``; Odoo
owns the numbers (FPA §4/§6).

**Replaces** ``ncollection_mis_templates``' Balance Sheet (`mis_report_bs`). The
groupings below are a deliberate 1:1 transcription of that template's KPI
expressions, so the two produce identical figures during the transition; the
retirement itself is #117 [F2-T07].

Grouping is by ``account_type`` — Odoo-core selection values, identical across
every chart of accounts including ``l10n_ae`` — and NEVER by hardcoded code
prefixes, so it reconciles on the UAE CoA (P3-T05, #45) rather than a generic
numbering.
"""
from odoo import fields, models
from odoo.tools.misc import format_date

# ---------------------------------------------------------------------------
# Parity map — transcribed 1:1 from
#   ncollection_mis_templates/data/mis_report_balance_sheet.xml
# `bale` (cumulative ending balance) == our _nc_closing_balances().
# `sign`: -1 for credit-normal groups, which mis negates to present positive
# figures. tests/test_bs_pl.py holds an INDEPENDENT transcription of this same
# table and asserts the two agree — so a silent edit here fails the build.
# ---------------------------------------------------------------------------
_BS_SECTIONS = [
    ('assets', "ASSETS", [
        ('current_assets', "Current Assets", 1,
         ('asset_receivable', 'asset_cash', 'asset_current', 'asset_prepayments')),
        ('fixed_assets', "Fixed & Other Assets", 1,
         ('asset_non_current', 'asset_fixed')),
    ], "TOTAL ASSETS"),
    ('liabilities_equity', "LIABILITIES & EQUITY", [
        ('current_liabilities', "Current Liabilities", -1,
         ('liability_payable', 'liability_credit_card', 'liability_current')),
        ('long_term_liabilities', "Long Term Liabilities", -1,
         ('liability_non_current',)),
        ('equity', "Equity", -1,
         ('equity', 'equity_unaffected')),
        # The current + prior years' net result. Odoo COMPUTES this rather than
        # posting it, so without this bucket the statement would not balance.
        # `expense_other` was missing here until #411, so a book using one
        # produced a Balance Sheet that did not balance — by exactly that
        # account's balance. The omission came from the mis template this
        # bucket transcribes, which is OUR module and was corrected with it,
        # so parity is preserved rather than broken.
        ('accumulated_earnings', "Accumulated Earnings", -1,
         ('income', 'income_other', 'expense', 'expense_other',
          'expense_direct_cost', 'expense_depreciation')),
    ], "TOTAL LIABILITIES & EQUITY"),
]


class NcollectionBalanceSheet(models.TransientModel):
    _name = 'ncollection.account.report.balance.sheet'
    # Comparison mixin first: it supplies _nc_columns()/_nc_list_view_ref(),
    # which the engine declares abstract.
    _inherit = ['ncollection.account.report.comparison', 'ncollection.account.report.zero',
                'ncollection.account.report.basis',
                'ncollection.account.report']
    _description = 'Balance Sheet'

    comparison_type = fields.Selection(default='none')

    def _nc_report_title(self):
        return self.env._("Balance Sheet")

    def _nc_report_action_ref(self):
        # Unique report_name per action — sharing one renders every wizard
        # against the FIRST action's model (see report_templates.xml).
        return 'ncollection_account_reports.action_report_balance_sheet'

    def _nc_move_line_domain(self, account=None, partner=None):
        """Drill-down must show the SAME journal items the displayed figure is
        made of.

        The engine's default bounds on ``date >= date_from``, which is right for
        a period report. A Balance Sheet figure is CUMULATIVE to ``date_to``
        (``_nc_closing_balances``), so the default would open a list whose total
        silently excludes everything before ``date_from`` — a row reading 1,100
        that drills into 700. Bound on the closing date only.
        """
        return self._nc_filter_domain(account=account, partner=partner) + [
            ('date', '<=', self.date_to)]

    def _nc_drill_action(self, account):
        """R11 (release twelve): a VAT Payable / VAT Receivable of an automatic VAT settlement group opens its
        balance detail (as of this report's date, so the detail's closing IS the figure clicked); any other account
        opens its journal items exactly as before."""
        detail = self.env['ncollection.vat.position.detail'].nc_open_for(account, self.company_id, self.date_to)
        if detail:
            return detail
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._("Journal Items — %s", account.display_name),
            'res_model': 'account.move.line', 'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': self._nc_drill_domain(account=account), 'target': 'current',
        }

    def _nc_period_label(self, date_from, date_to):
        return self.env._("As of %s", format_date(self.env, date_to))

    def _nc_heading_totals(self):
        return {'section_%s' % section: '%s_total' % section for section, _l, _b, _t in _BS_SECTIONS}

    def _nc_type_names(self):
        _ = self.env._
        return {'asset_cash': _("Bank and Cash"), 'asset_receivable': _("Receivables"),
                'asset_current': _("Other Current Assets"), 'asset_prepayments': _("Prepayments"),
                'asset_fixed': _("Fixed Assets"), 'asset_non_current': _("Non-current Assets"),
                'liability_payable': _("Payables"), 'liability_credit_card': _("Credit Cards"),
                'liability_current': _("Other Current Liabilities")}

    def _nc_arrange_rows(self, rows):
        """The accounts of a bucket under their kind (Bank and Cash, Receivables...), each with its subtotal. A bucket
        the user arranged with Account Groups keeps that arrangement."""
        rows = super()._nc_arrange_rows(rows)
        names = self._nc_type_names()
        buckets = {key: types for _s, _l, group, _t in _BS_SECTIONS for key, _b, _sign, types in group
                   if all(kind in names for kind in types)}
        kinds = {a.id: a.account_type for a in self.env['account.account'].browse(
            [row['account_id'] for row in rows if row.get('account_id')])}
        numeric = [c['key'] for c in self._nc_columns() if c['type'] == 'monetary'] + ['balance']
        out, i = [], 0
        while i < len(rows):
            head = rows[i]
            out.append(head)
            i += 1
            if head.get('key') not in buckets:
                continue
            members = []
            while i < len(rows) and (rows[i].get('level') or 0) > head['level']:
                members.append(rows[i])
                i += 1
            if not members or not all(row.get('account_id') for row in members):
                out += members
                continue
            for kind in sorted(buckets[head['key']], key=list(names).index):
                mine = [row for row in members if kinds.get(row['account_id']) == kind]
                if not mine:
                    continue
                figures = {key: sum(row.get(key) or 0.0 for row in mine) for key in numeric}
                group = self._nc_comparison_row(names[kind], figures.get('current_amount', 0.0),
                                                figures.get('previous_amount', 0.0), level=head['level'] + 1,
                                                key='group_type_%s' % kind)
                out.append(dict(group, **figures))
                out += [dict(row, level=head['level'] + 2) for row in mine]
        return out

    def _nc_grand_keys(self):
        return tuple('%s_total' % section for section, _l, _b, _t in _BS_SECTIONS)

    # ---- computation -----------------------------------------------------

    def _nc_bucket_totals(self, record):
        """``(totals, details, raw)`` for one period, using cumulative closing
        balances (a position, not a flow):

        * ``totals``  — ``{bucket_key: signed total}``
        * ``details`` — ``{bucket_key: [(account, signed balance)]}``
        * ``raw``     — ``{account_id: signed balance}``, for per-account
          comparison lookups without a second query.
        """
        balances = record._nc_closing_balances()
        # active_test=False: an ARCHIVED account can still carry a balance;
        # dropping it would silently understate the section (and unbalance the
        # statement). Mirrors the engine's _nc_opening_balances.
        accounts = self.env['account.account'].with_context(
            active_test=False).browse(list(balances))
        totals, details, raw = {}, {}, {}
        for _section, _label, buckets, _total_label in _BS_SECTIONS:
            for key, _blabel, sign, types in buckets:
                rows = [(a, balances[a.id] * sign)
                        for a in accounts if a.account_type in types]
                totals[key] = sum(balance for _a, balance in rows)
                details[key] = sorted(rows, key=lambda r: r[0].code or '')
                raw.update({a.id: balance for a, balance in rows})
        return totals, details, raw

    def _nc_compute_lines(self):
        """Section headers, per-account detail (drill-down), section subtotals
        and the two grand totals — which are equal when the books balance."""
        self.ensure_one()
        current, detail, _raw = self._nc_bucket_totals(self)
        comparison = self._nc_comparison_record()
        # ONE extra aggregate query for the whole comparison period — never one
        # per account row.
        previous, _pdetail, previous_by_account = (
            self._nc_bucket_totals(comparison) if comparison is not None
            else ({}, {}, {}))
        _pdetail = _pdetail or {}

        rows = []
        for _section, section_label, buckets, total_label in _BS_SECTIONS:
            rows.append(self._nc_comparison_row(
                self.env._(section_label), 0.0, 0.0, level=0, key='section_' + _section))
            section_current = section_previous = 0.0
            for key, bucket_label, _sign, _types in buckets:
                cur, prev = current.get(key, 0.0), previous.get(key, 0.0)
                section_current += cur
                section_previous += prev
                rows.append(self._nc_comparison_row(self.env._(bucket_label), cur, prev, level=1, key=key))
                visible = [row for row in self._nc_detail_rows(
                    detail.get(key, ()), _pdetail.get(key, ()), previous_by_account)
                    if not self._nc_skip_zero(row[1], row[2])]
                rows.extend(self._nc_group_rows(visible, key))
            rows.append(self._nc_comparison_row(
                self.env._(total_label), section_current, section_previous, level=0, key=_section + '_total'))
        return rows

    def _nc_group_rows(self, detail_rows, bucket_key, base_level=2):
        """R05 (release twelve): a bucket's account rows nested under the user's Account Groups
        (``ncollection.account.group``, ncollection_account_core): a group row carries the subtotal of every account
        beneath it (its subgroups included), then its subgroups, then its own accounts; accounts with no group follow
        at the bucket's level, exactly as before.

        Built ONLY from the rows already in the bucket, so a group never adds or repeats money: a group whose accounts
        sit in two buckets (say Current and Fixed Assets) shows in each with that bucket's accounts only, and the
        bucket
        subtotal above is unchanged. A group with no visible account in the bucket is not shown at all."""
        Group = self.env['ncollection.account.group']
        accounts = self.env['account.account'].browse([account.id for account, _b, _p in detail_rows])
        chains = Group._nc_tree_for(accounts)
        root = {'children': {}, 'accounts': []}
        for account, balance, prior in detail_rows:
            node = root
            for group in chains.get(account.id) or ():
                node = node['children'].setdefault(group, {'children': {}, 'accounts': []})
            node['accounts'].append((account, balance, prior))

        def total(node):
            current = sum(balance for _a, balance, _p in node['accounts'])
            previous = sum(prior for _a, _b, prior in node['accounts'])
            for child in node['children'].values():
                child_current, child_previous = total(child)
                current += child_current
                previous += child_previous
            return current, previous

        out = []

        def emit(node, level):
            for group in sorted(node['children'], key=lambda g: (g.complete_sequence or '', g.id)):
                child = node['children'][group]
                current, previous = total(child)
                out.append(self._nc_comparison_row(group.name, current, previous, level=level,
                                                   key='group_%s_%s' % (group.id, bucket_key)))
                emit(child, level + 1)
            for account, balance, prior in node['accounts']:
                out.append(self._nc_comparison_row(account.display_name, balance, prior, level=level,
                                                   account_id=account.id))

        emit(root, base_level)
        return out

    def _nc_detail_rows(self, current_rows, previous_rows, previous_by_account):
        """Per-account rows for a bucket, over the UNION of both periods.

        An account with a balance only in the COMPARISON period (written off
        during the current one) still belongs on the report: its money is inside
        the bucket's Previous subtotal either way, so omitting its row makes the
        visible rows fail to add up to the subtotal above them.
        """
        seen = {account.id: (account, balance) for account, balance in current_rows}
        merged = [(account, balance, previous_by_account.get(account.id, 0.0))
                  for account, balance in current_rows]
        merged += [(account, 0.0, prior)
                   for account, prior in previous_rows if account.id not in seen]
        return sorted(merged, key=lambda row: row[0].code or '')

    def _nc_totals(self):
        """``(total_assets, total_liabilities_and_equity)`` — the balancing
        identity, for tests and for F3 dashboards that want the two headline
        figures without parsing rendered rows.

        Runs its own aggregate — it does NOT reuse a previous
        ``_nc_compute_lines()`` result. Today no caller does both on one record;
        a caller that starts to (F2-T08 / F3) should hold the result.
        """
        self.ensure_one()
        totals = self._nc_bucket_totals(self)[0]
        return (sum(totals[k] for k, _l, _s, _t in _BS_SECTIONS[0][2]),
                sum(totals[k] for k, _l, _s, _t in _BS_SECTIONS[1][2]))
