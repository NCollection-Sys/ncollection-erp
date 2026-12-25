# -*- coding: utf-8 -*-
"""Site cash held by a person or a site. The money is Odoo's: a payment out, entries that settle it, a payment back.

    balance = paid out (or opening) - approved expenses charged to it - returned

A custody is not a cost. Only the expenses charged to it are, and each one once."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class ConstructionCustody(models.Model):
    _name = 'ncollection.construction.custody'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Site custody'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    holder_type = fields.Selection([('employee', 'Employee'), ('engineer', 'Engineer'), ('manager', 'Manager'),
                                    ('site', 'Site')], default='engineer', required=True)
    partner_id = fields.Many2one('res.partner', string='Holder', required=True, index=True, ondelete='restrict',
                                 check_company=True,
                                 help="Who answers for the money. A site has a responsible person too.")
    site = fields.Char()
    purpose = fields.Char(required=True)
    date = fields.Date(default=fields.Date.context_today, required=True)
    due_date = fields.Date(string='Settle by')
    amount = fields.Monetary(required=True)
    is_opening = fields.Boolean(string='Opening balance', readonly=True, copy=False,
                                help="Already in the ledger: it is followed here and never paid again.")
    payment_ids = fields.Many2many('account.payment', 'nc_construction_custody_payment_rel', 'custody_id',
                                   'payment_id',
                                   string='Payments', readonly=True, copy=False)
    expense_ids = fields.One2many('ncollection.construction.expense', 'custody_id', string='Expenses')
    disbursed_amount = fields.Monetary(string='Paid out', compute='_compute_balance', compute_sudo=True)
    spent_amount = fields.Monetary(string='Settled', compute='_compute_balance', compute_sudo=True)
    returned_amount = fields.Monetary(string='Returned', compute='_compute_balance', compute_sudo=True)
    balance = fields.Monetary(compute='_compute_balance', compute_sudo=True)
    overdue_days = fields.Integer(compute='_compute_balance', compute_sudo=True)
    state = fields.Selection(selection_add=[('closed', 'Closed')], ondelete={'closed': 'set default'})

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'The amount must be positive.')
    _nc_report = 'ncollection_construction.report_custody'

    @api.depends('payment_ids.state', 'expense_ids.state', 'expense_ids.amount_total', 'is_opening', 'state',
                 'due_date')
    def _compute_balance(self):
        today = fields.Date.context_today(self)
        for custody in self:
            live = custody.payment_ids.filtered(lambda p: p.state in ('in_process', 'paid'))
            out = sum(live.filtered(lambda p: p.payment_type == 'outbound').mapped('amount_company_currency_signed'))
            opened = custody.is_opening and custody.state in ('approved', 'closed')
            custody.disbursed_amount = custody.amount if opened else abs(out)
            custody.returned_amount = sum(
                live.filtered(lambda p: p.payment_type == 'inbound').mapped('amount_company_currency_signed'))
            custody.spent_amount = sum(
                custody.expense_ids.filtered(lambda e: e.state == 'approved').mapped('amount_total'))
            custody.balance = custody.disbursed_amount - custody.spent_amount - custody.returned_amount
            late = custody.balance > 0 and custody.due_date and custody.due_date < today
            custody.overdue_days = (today - custody.due_date).days if late else 0

    @api.constrains('holder_type', 'site')
    def _check_site(self):
        for custody in self:
            if custody.holder_type == 'site' and not (custody.site or '').strip():
                raise ValidationError(self.env._("Name the site."))

    @api.model_create_multi
    def create(self, vals_list):
        custodies = super().create(vals_list)
        for custody in custodies:
            custody.sudo().name = self.env['ir.sequence'].with_company(custody.company_id).next_by_code(
                'ncollection.construction.custody') or '/'
        return custodies

    def _approval_amount(self):
        return self.amount

    def _before_cancel(self):
        if self.disbursed_amount or self.spent_amount:
            raise UserError(self.env._("Money moved on this custody. Settle it and close it instead."))

    # ------------------------------------------------------------------ money
    def _account(self):
        """Where this custody sits: the account it was paid out on, also after the policy named another."""
        paid = self.payment_ids.filtered(lambda p: p.state in ('in_process', 'paid')).destination_account_id[:1]
        return paid or self.env['ncollection.construction.policy']._for(
            self.company_id, None, 'custody_account_id').custody_account_id

    def _pay(self, direction, amount, journal, date):
        """A standard payment on the custody account, posted. The bank side stays Odoo's outstanding account until the
        statement arrives, exactly as for any other payment."""
        self.ensure_one()
        if journal.company_id != self.company_id or journal.type not in ('bank', 'cash'):
            raise UserError(self.env._("Choose a bank or cash journal of %s.", self.company_id.name))
        payment = self.env['account.payment'].with_company(self.company_id).create({
            'payment_type': direction, 'partner_type': 'customer', 'partner_id': self.partner_id.id, 'amount': amount,
            'currency_id': self.currency_id.id, 'journal_id': journal.id, 'date': date, 'memo': self.name,
            'destination_account_id': self._account().id})
        if not payment.outstanding_account_id:
            payment.outstanding_account_id = payment._get_outstanding_account(direction)
        payment.action_post()
        if not payment.move_id:
            raise UserError(self.env._("The payment made no journal entry. Check the payment method of the journal."))
        self.payment_ids = [(4, payment.id)]
        self._reconcile()
        return payment

    def _reconcile(self):
        """Match what came back or was spent against what was paid out, oldest first."""
        account = self._account()
        moves = self.payment_ids.move_id | self.expense_ids.filtered(lambda e: e.state == 'approved').move_id
        lines = moves.filtered(lambda m: m.state == 'posted').line_ids.filtered(
            lambda x: x.account_id == account and not x.reconciled)
        if lines.filtered(lambda x: x.balance > 0) and lines.filtered(lambda x: x.balance < 0):
            lines.reconcile()

    def _disburse(self, journal, date):
        self._construction_lock()
        if self.state != 'approved' or self.is_opening:
            raise UserError(self.env._("Only an approved custody is paid out, and an opening balance never is."))
        if self.disbursed_amount or self.payment_ids.filtered(lambda p: p.state == 'draft'):
            raise UserError(self.env._("This custody was already paid out."))
        return self._pay('outbound', self.amount, journal, date)

    def _return(self, amount, journal, date):
        self._construction_lock()
        if self.state != 'approved':
            raise UserError(self.env._("This custody is not open."))
        if amount <= 0 or self.currency_id.compare_amounts(amount, self.balance) > 0:
            raise UserError(self.env._("Only %s is still held.", self.currency_id.format(self.balance)))
        return self._pay('inbound', amount, journal, date)

    def action_return(self):
        self.ensure_one()
        self._require_group('accountant')
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'ncollection.construction.pay.wizard',
                'view_mode': 'form',
                'target': 'new', 'name': self.env._('Return the rest'),
                'context': {'default_custody_id': self.id, 'default_operation': 'return',
                            'default_amount': self.balance}}

    def action_disburse(self):
        self.ensure_one()
        self._require_group('accountant')
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'ncollection.construction.pay.wizard',
                'view_mode': 'form',
                'target': 'new', 'name': self.env._('Pay out'),
                'context': {'default_custody_id': self.id, 'default_operation': 'disburse',
                            'default_amount': self.amount}}

    def action_close(self):
        self._require_group('accountant')
        for custody in self:
            custody.check_access('read')
            custody.sudo()._construction_lock()
            if custody.state != 'approved':
                raise UserError(self.env._("This custody is not open."))
            if not custody.currency_id.is_zero(custody.balance):
                raise UserError(self.env._("%s is still held. Settle or return it first.",
                                           custody.currency_id.format(custody.balance)))
            if custody.expense_ids.filtered(lambda e: e.state == 'submitted'):
                raise UserError(self.env._("An expense of this custody is still in review."))
            custody.sudo().state = 'closed'
        return True

    def write(self, vals):
        if 'payment_ids' in vals and not self.env.su:
            raise AccessError(self.env._("The status changes only through its own buttons."))
        return super().write(vals)

    def _nc_print_kind_label(self):
        return self.env._('Site custody')
