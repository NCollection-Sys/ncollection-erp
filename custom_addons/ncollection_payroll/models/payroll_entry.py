# -*- coding: utf-8 -*-
"""One salary entry for a whole batch, without the names of the employees (a company's choice).

OCA books each payslip in its own entry. With the choice on, confirming a batch keeps those entries as drafts, books
their sum - one line per rule, account and analytic distribution, no partner - and drops the drafts. The payslips then
share the entry: salaries are paid and cancelled for the whole batch, never for one employee."""
from collections import defaultdict

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import frozendict

from .hr_payslip import NC_INTERNAL
from .payroll_payment import check_manager


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_merged_entry = fields.Boolean(
        'One entry per batch, without names',
        help="The salaries of a batch are booked in one entry with no employee on it, and paid together.")


class AccountMove(models.Model):
    _inherit = 'account.move'

    def action_post(self):
        if self.env.context.get('nc_payroll_merge') is NC_INTERNAL:         # an object: no client can send it
            return False
        return super().action_post()


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_merged = fields.Boolean('Booked with the batch', readonly=True, copy=False)

    def _nc_salary_payable_lines(self):
        """The merged entry has no partner on its net salary: it is the line on the account of the NET rule."""
        lines = super(HrPayslip, self.filtered(lambda s: not s.nc_merged))._nc_salary_payable_lines()
        for slip in self.filtered(lambda s: s.nc_merged and s.move_id.state == 'posted'):
            accounts = slip.line_ids.filtered(lambda ln: ln.code == 'NET').salary_rule_id.with_company(
                slip.company_id).account_credit
            lines |= slip.move_id.line_ids.filtered(
                lambda ln, accounts=accounts: ln.account_id in accounts and ln.credit > 0
                and ln.account_id.account_type == 'liability_payable')
        return lines

    def _nc_open_salary(self):
        if not self.nc_merged:
            return super()._nc_open_salary()
        lines = self.sudo()._nc_salary_payable_lines()
        credit = sum(lines.mapped('credit'))
        return self._nc_net() * abs(sum(lines.mapped('amount_residual'))) / credit if credit else self._nc_net()

    def action_nc_register_payment(self):
        merged = self.filtered('nc_merged').move_id
        if merged and self.search_count([('move_id', 'in', merged.ids), ('id', 'not in', self.ids)], limit=1):
            raise UserError(self.env._('These salaries are booked together: pay them from their batch.'))
        return super().action_nc_register_payment()

    def _nc_merge_entries(self, name):
        groups = defaultdict(self.browse)
        for slip in self.filtered(lambda s: s.move_id.state == 'draft'):
            groups[slip.company_id, slip.journal_id, slip.move_id.date] |= slip
        for (company, journal, date), slips in groups.items():
            drafts, sums = slips.move_id, defaultdict(float)
            for line in drafts.line_ids:
                key = frozendict({
                    'name': line.name, 'account_id': line.account_id.id,
                    'analytic': frozendict(line.analytic_distribution or {}), 'tax_line_id': line.tax_line_id.id,
                    'tax_ids': tuple(line.tax_ids.ids), 'tax_tag_ids': tuple(line.tax_tag_ids.ids),
                    'tax_repartition_line_id': line.tax_repartition_line_id.id})
                sums[key] += line.debit - line.credit
            rows = []
            for key, balance in sums.items():
                balance = company.currency_id.round(balance)
                if not company.currency_id.is_zero(balance):
                    rows.append((0, 0, {
                        'name': key['name'], 'account_id': key['account_id'], 'debit': max(balance, 0.0),
                        'credit': max(-balance, 0.0), 'analytic_distribution': dict(key['analytic']) or False,
                        'tax_line_id': key['tax_line_id'], 'tax_ids': [(6, 0, key['tax_ids'])],
                        'tax_tag_ids': [(6, 0, key['tax_tag_ids'])],
                        'tax_repartition_line_id': key['tax_repartition_line_id']}))
            move = self.env['account.move'].create({'ref': name, 'narration': name, 'journal_id': journal.id,
                                                    'date': date, 'line_ids': rows})
            slips.with_context(nc_payroll_internal=NC_INTERNAL).write({'move_id': move.id, 'nc_merged': True})
            drafts.with_context(force_delete=True).unlink()
            move.action_post()


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    def action_nc_recompute(self):
        """Compute again every payslip of the batch that is still open."""
        for run in self:
            run.slip_ids.filtered(lambda s: s.state in ('draft', 'verify')).compute_sheet()

    def action_nc_cancel_payslips(self):
        """The correction of a whole batch: its salary entries are reversed, then it can go back to draft."""
        check_manager(self.env, self.env._('Only a payroll manager cancels a payslip.'))
        for run in self:
            run.slip_ids.filtered(lambda s: s.state == 'done').action_payslip_cancel()
            run.message_post(body=self.env._('The confirmed payslips were cancelled by %s.', self.env.user.name))
