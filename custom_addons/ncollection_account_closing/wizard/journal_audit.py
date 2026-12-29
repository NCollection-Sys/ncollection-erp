# -*- coding: utf-8 -*-
"""Journal Audit: each journal of the period with what it holds: entries, debit, credit, tax, and the numbers missing
from its sequence (a deleted or renumbered entry shows here)."""
from odoo import models


class NcJournalAudit(models.TransientModel):
    _name = 'ncollection.account.report.journal.audit'
    _inherit = ['ncollection.account.report']
    _description = 'Journal Audit'

    def _nc_report_title(self):
        return self.env._("Journal Audit")

    def _nc_supports_comparison(self):
        return False

    def _nc_report_action_ref(self):
        return 'ncollection_account_closing.action_report_journal_audit'

    def _nc_list_view_ref(self):
        return 'ncollection_account_closing.view_report_line_journal_audit_list'

    def _nc_columns(self):
        return [{'key': 'label', 'label': self.env._("Journal"), 'type': 'char'},
                {'key': 'opening_balance', 'label': self.env._("Tax"), 'type': 'monetary'},
                {'key': 'debit', 'label': self.env._("Debit"), 'type': 'monetary'},
                {'key': 'credit', 'label': self.env._("Credit"), 'type': 'monetary'}]

    def _nc_compute_lines(self):
        self.ensure_one()
        Line, domain = self.env['account.move.line'], self._nc_move_line_domain()
        taxes = dict(Line._read_group(domain + [('tax_line_id', '!=', False)], ['journal_id'], ['balance:sum']))
        rows, totals = [], [0.0, 0.0]
        for journal, debit, credit, count in sorted(
                Line._read_group(domain, ['journal_id'], ['debit:sum', 'credit:sum', 'move_id:count_distinct']),
                key=lambda r: (r[0].type, r[0].sequence, r[0].id)):
            tax = taxes.get(journal, 0.0)
            gaps = self.env['account.move'].search_count([
                ('journal_id', '=', journal.id), ('date', '>=', self.date_from), ('date', '<=', self.date_to),
                ('made_sequence_gap', '=', True)])
            label = self.env._("%(journal)s · %(count)s entries", journal=journal.display_name, count=count)
            if gaps:
                label += ' · ' + self.env._("%s gaps in the numbers", gaps)
            rows.append({'label': label, 'opening_balance': -tax if journal.type == 'sale' else tax, 'debit': debit,
                         'credit': credit, 'level': 1})
            totals = [totals[0] + debit, totals[1] + credit]
        if rows:
            rows.append({'label': self.env._("TOTAL"), 'debit': totals[0], 'credit': totals[1], 'level': 0})
        return rows
