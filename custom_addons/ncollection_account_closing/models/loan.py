# -*- coding: utf-8 -*-
"""Loans received by the company: the repayment plan, and one journal entry per instalment.

The money itself arrives through the bank as usual, matched against the loan's long-term account. On the date of each
instalment an entry books what is due: principal out of the long-term debt, interest as an expense, both onto the
short-term account the bank payment is then matched with. ``Current portion`` moves what falls due in the next twelve
months to the short-term account for a balance sheet date, and back on the following day."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class NcLoan(models.Model):
    _name = 'ncollection.loan'
    _description = 'Loan'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_start desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    partner_id = fields.Many2one('res.partner', string='Lender', tracking=True)
    state = fields.Selection(
        [('draft', 'Draft'), ('running', 'Running'), ('closed', 'Closed'), ('cancelled', 'Cancelled')],
        default='draft', required=True, readonly=True, tracking=True, copy=False)
    amount = fields.Monetary(string='Amount Borrowed', required=True, tracking=True)
    rate = fields.Float(string='Yearly Interest %', digits=(16, 4), tracking=True)
    duration = fields.Integer(string='Duration (months)', default=12, required=True, tracking=True)
    date_start = fields.Date(string='Loan Date', required=True, default=fields.Date.context_today, tracking=True)
    date_first = fields.Date(string='First Instalment', compute='_compute_date_first', store=True, readonly=False,
                             required=True, precompute=True)
    method = fields.Selection(
        [('annuity', 'Equal instalments'), ('principal', 'Equal principal'), ('bullet', 'Principal at the end')],
        string='Repayment', default='annuity', required=True)
    journal_id = fields.Many2one('account.journal', required=True, check_company=True,
                                 domain="[('type', '=', 'general')]", default=lambda self: self._default_journal())
    long_term_account_id = fields.Many2one(
        'account.account', string='Long-Term Account', required=True, check_company=True,
        domain="[('account_type', 'in', ('liability_non_current', 'liability_current'))]")
    short_term_account_id = fields.Many2one(
        'account.account', string='Short-Term Account', required=True, check_company=True,
        domain="[('account_type', '=', 'liability_current')]",
        help="What is due now. The bank payment of an instalment is matched with this account.")
    expense_account_id = fields.Many2one(
        'account.account', string='Interest Expense', required=True, check_company=True,
        domain="[('account_type', 'in', ('expense', 'expense_other'))]")
    line_ids = fields.One2many('ncollection.loan.line', 'loan_id', string='Instalments', copy=False)
    move_ids = fields.One2many('account.move', 'nc_loan_id', string='Journal Entries')
    move_count = fields.Integer(compute='_compute_figures')
    interest_total = fields.Monetary(compute='_compute_figures', string='Total Interest')
    outstanding = fields.Monetary(compute='_compute_figures', string='Outstanding Balance',
                                  help="Principal not yet booked as due.")

    def _default_journal(self):
        return self.env['account.journal'].search(
            [*self.env['account.journal']._check_company_domain(self.env.company), ('type', '=', 'general')], limit=1)

    @api.depends('date_start')
    def _compute_date_first(self):
        for loan in self:
            loan.date_first = loan.date_start and loan.date_start + relativedelta(months=1)

    @api.depends('line_ids.interest', 'line_ids.principal', 'line_ids.move_id.state', 'move_ids', 'amount')
    def _compute_figures(self):
        for loan in self:
            loan.move_count = len(loan.move_ids)
            loan.interest_total = sum(loan.line_ids.mapped('interest'))
            loan.outstanding = loan.amount - sum(
                loan.line_ids.filtered(lambda li: li.move_id.state == 'posted').mapped('principal'))

    @api.constrains('amount', 'rate', 'duration', 'date_start', 'date_first')
    def _check_terms(self):
        for loan in self:
            if loan.amount <= 0 or loan.duration < 1 or loan.duration > 600 or not 0 <= loan.rate <= 100:
                raise ValidationError(self.env._(
                    "A loan needs a positive amount, 1 to 600 months, and a yearly interest between 0 and 100%."))
            if loan.date_first < loan.date_start:
                raise ValidationError(self.env._("The first instalment cannot be before the loan itself."))

    def _nc_plan(self):
        """[(date, principal, interest)]: the last instalment takes the rounding, so the principal adds up exactly."""
        self.ensure_one()
        months, balance, rate = self.duration, self.amount, self.rate / 1200.0
        rounding = self.currency_id.round
        annuity = balance / months if not rate else balance * rate / (1 - (1 + rate) ** -months)
        plan = []
        for i in range(months):
            interest = rounding(balance * rate)
            if i == months - 1:
                principal = balance
            elif self.method == 'annuity':
                principal = rounding(annuity) - interest
            else:
                principal = rounding(self.amount / months) if self.method == 'principal' else 0.0
            principal = rounding(principal)
            plan.append((self.date_first + relativedelta(months=i), principal, interest))
            balance = rounding(balance - principal)
        return plan

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([dict(vals, state='draft') for vals in vals_list])

    def write(self, vals):
        if 'state' in vals and not self.env.su:
            raise AccessError(self.env._("Use the buttons of the loan."))
        return super().write(vals)

    def _nc_set_state(self, state):
        self.check_access('write')
        self.sudo().state = state

    def action_compute(self):
        for loan in self:
            if loan.state != 'draft':
                raise UserError(self.env._("The plan of a confirmed loan no longer changes. Reset it to draft first."))
            loan.line_ids = [Command.clear()] + [
                Command.create({'date': day, 'principal': principal, 'interest': interest})
                for day, principal, interest in loan._nc_plan()]

    def action_confirm(self):
        for loan in self:
            if loan.state != 'draft':
                continue
            if not loan.line_ids:
                loan.action_compute()
            if loan.currency_id.compare_amounts(sum(loan.line_ids.mapped('principal')), loan.amount):
                raise UserError(self.env._(
                    "The principal of the instalments is not the amount borrowed. Compute the plan again."))
            today = fields.Date.context_today(self)
            for line in loan.line_ids:
                line.move_id = self.env['account.move'].create(loan._nc_entry_vals(
                    line.date, self.env._("%(loan)s: instalment %(date)s", loan=loan.name, date=line.date), [
                        (loan.long_term_account_id, line.principal),
                        (loan.expense_account_id, line.interest),
                        (loan.short_term_account_id, -(line.principal + line.interest))],
                    auto_post='at_date' if line.date > today else 'no'))
            loan.line_ids.move_id._post(soft=True)
            loan._nc_set_state('running')

    def _nc_entry_vals(self, day, label, amounts, **extra):
        self.ensure_one()
        return dict({
            'move_type': 'entry', 'journal_id': self.journal_id.id, 'date': day, 'ref': label, 'nc_loan_id': self.id,
            'line_ids': [Command.create({
                'name': label, 'account_id': account.id, 'partner_id': self.partner_id.id,
                'debit': max(amount, 0.0), 'credit': max(-amount, 0.0)})
                for account, amount in amounts if amount]}, **extra)

    def action_current_portion(self):
        """What is due within twelve months, shown as short-term debt on the last day of the previous month."""
        self.ensure_one()
        if self.state != 'running':
            raise UserError(self.env._("Only a running loan has a current portion."))
        day = fields.Date.context_today(self) + relativedelta(day=1, days=-1)
        due = sum(self.line_ids.filtered(
            lambda li: day < li.date <= day + relativedelta(years=1)).mapped('principal'))
        if not due:
            raise UserError(self.env._("Nothing of this loan falls due in the twelve months after %s.", day))
        label = self.env._("%(loan)s: current portion at %(date)s", loan=self.name, date=day)
        if self.move_ids.filtered(lambda m: m.date == day and m.state == 'posted' and m.ref == label):
            raise UserError(self.env._("The current portion at %s is already booked.", day))
        accounts = self.long_term_account_id, self.short_term_account_id
        moves = self.env['account.move'].create([
            self._nc_entry_vals(day, label, [(accounts[0], due), (accounts[1], -due)]),
            self._nc_entry_vals(day + timedelta(days=1), self.env._("Reversal of: %s", label),
                                [(accounts[1], due), (accounts[0], -due)])])
        moves._post(soft=False)
        return self.action_open_moves()

    def action_draft(self):
        for loan in self:
            if loan.state == 'closed':
                raise UserError(self.env._("“%s” is closed and keeps its entries.", loan.name))
            # what an earlier reset already reversed is done with
            moves = loan.move_ids.filtered(lambda m: not m.reversal_move_ids)
            if moves.line_ids.filtered(lambda li: li.matched_debit_ids or li.matched_credit_ids):
                raise UserError(self.env._(
                    "Some instalments of “%s” are matched with payments. Undo the matching first.", loan.name))
            loan._nc_set_state('draft')
            loan.line_ids.move_id = False
            moves.with_context(force_delete=True)._unlink_or_reverse()

    def action_cancel(self):
        self.action_draft()
        self._nc_set_state('cancelled')

    def action_close(self):
        for loan in self:
            if loan.line_ids.filtered(lambda li: li.move_id.state != 'posted'):
                raise UserError(self.env._("Some instalments of “%s” are not booked yet.", loan.name))
            loan._nc_set_state('closed')

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(loan.state in ('running', 'closed') for loan in self):
            raise UserError(self.env._("A confirmed loan cannot be deleted. Cancel it first."))

    def action_open_moves(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Journal Entries"), 'res_model': 'account.move',
                'view_mode': 'list,form',
                'views': [(self.env.ref('account.view_move_tree').id, 'list'), (False, 'form')],
                'domain': [('nc_loan_id', '=', self.id)], 'context': {'create': False}}


class NcLoanLine(models.Model):
    _name = 'ncollection.loan.line'
    _description = 'Loan Instalment'
    _order = 'date, id'

    loan_id = fields.Many2one('ncollection.loan', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='loan_id.company_id', store=True)
    currency_id = fields.Many2one(related='loan_id.currency_id')
    date = fields.Date(required=True)
    principal = fields.Monetary()
    interest = fields.Monetary()
    payment = fields.Monetary(compute='_compute_payment', store=True)
    balance = fields.Monetary(compute='_compute_balance', string='Remaining Principal')
    move_id = fields.Many2one('account.move', string='Entry', readonly=True, copy=False)
    move_state = fields.Selection(related='move_id.state', string='Status')

    @api.depends('principal', 'interest')
    def _compute_payment(self):
        for line in self:
            line.payment = line.principal + line.interest

    @api.depends('loan_id.amount', 'loan_id.line_ids.principal', 'loan_id.line_ids.date')
    def _compute_balance(self):
        for loan in self.loan_id:
            left = loan.amount
            for line in loan.line_ids.sorted(lambda li: (li.date, li._origin.id or 0)):
                left -= line.principal
                line.balance = left

    def write(self, vals):
        if {'date', 'principal', 'interest', 'loan_id'} & vals.keys() and any(
                li.loan_id.state != 'draft' for li in self):
            raise UserError(self.env._("The plan of a confirmed loan no longer changes. Reset it to draft first."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(line.loan_id.state in ('running', 'closed') for line in self):
            raise UserError(self.env._("The plan of a confirmed loan no longer changes. Reset it to draft first."))


class AccountMove(models.Model):
    _inherit = 'account.move'

    nc_loan_id = fields.Many2one('ncollection.loan', string='Loan', copy=False, index='btree_not_null', readonly=True)
