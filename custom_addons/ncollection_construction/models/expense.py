# -*- coding: utf-8 -*-
"""A site expense: what it was for, split over work items and cost types, and who funded it.

    custody    Dr cost / Cr custody of the holder        (an entry)
    vendor     a standard vendor bill                     (owed, then paid through a payment request)
    posted     already in the books (opening history)     (no entry at all; it only explains an existing one)"""
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

COST_TYPES = [('material', 'Material'), ('labor', 'Labour'), ('equipment', 'Equipment'),
              ('subcontract', 'Subcontract'),
              ('transport', 'Transport'), ('indirect', 'Indirect'), ('other', 'Other')]


class ConstructionExpense(models.Model):
    _name = 'ncollection.construction.expense'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Site expense'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    title = fields.Char(string='Description', required=True)
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(default=fields.Date.context_today, required=True)
    reference = fields.Char(string='Receipt number')
    funding = fields.Selection([('custody', 'Site custody'), ('vendor', 'Owed to the vendor'),
                                ('posted', 'Already in the books')], default='custody', required=True)
    custody_id = fields.Many2one('ncollection.construction.custody', index=True, ondelete='restrict',
                                 domain="[('project_id', '=', project_id), ('state', '=', 'approved')]")
    partner_id = fields.Many2one('res.partner', string='Paid to', ondelete='restrict')
    is_opening = fields.Boolean(string='Opening history', readonly=True, copy=False)
    line_ids = fields.One2many('ncollection.construction.expense.line', 'expense_id', copy=True)
    amount_untaxed = fields.Monetary(compute='_compute_amounts', store=True)
    amount_tax = fields.Monetary(string='Tax', compute='_compute_amounts', store=True)
    amount_total = fields.Monetary(string='Total', compute='_compute_amounts', store=True)
    move_id = fields.Many2one('account.move', string='Entry', readonly=True, copy=False)
    payment_state = fields.Selection(related='move_id.payment_state')

    _reference_unique = models.UniqueIndex(
        "(company_id, partner_id, reference, date) WHERE reference IS NOT NULL AND partner_id IS NOT NULL "
        "AND state NOT IN ('cancelled')", 'This receipt was already recorded.')
    _nc_report = 'ncollection_construction.report_expense'

    @api.depends('line_ids.amount', 'line_ids.tax_ids')
    def _compute_amounts(self):
        for expense in self:
            totals = expense._totals()
            expense.amount_untaxed = totals['base_amount_currency'] if totals \
                else sum(expense.line_ids.mapped('amount'))
            expense.amount_tax = totals['tax_amount_currency'] if totals else 0.0
            expense.amount_total = expense.amount_untaxed + expense.amount_tax

    def _totals(self):
        self.ensure_one()
        Tax = self.env['account.tax']
        rows = [Tax._prepare_base_line_for_taxes_computation(
            None, id=index, price_unit=line.amount, quantity=1.0, tax_ids=line.tax_ids._origin or line.tax_ids,
            currency_id=self.currency_id, partner_id=self.partner_id) for index, line in enumerate(self.line_ids)]
        if not rows or not self.currency_id:
            return False
        Tax._add_tax_details_in_base_lines(rows, self.company_id)
        Tax._round_base_lines_tax_details(rows, self.company_id)
        return Tax._get_tax_totals_summary(rows, self.currency_id, self.company_id)

    @api.constrains('funding', 'custody_id', 'partner_id', 'project_id')
    def _check_funding(self):
        for expense in self:
            if expense.funding == 'custody' and not expense.custody_id:
                raise ValidationError(self.env._("Choose the custody that paid."))
            if expense.funding == 'vendor' and not expense.partner_id:
                raise ValidationError(self.env._("Choose the vendor."))
            if expense.custody_id and expense.custody_id.company_id != expense.company_id:
                raise ValidationError(self.env._("The custody belongs to another company."))
            if expense.custody_id and expense.custody_id.project_id != expense.project_id:
                raise ValidationError(self.env._("%s belongs to another project.", expense.custody_id.name))

    @api.model_create_multi
    def create(self, vals_list):
        expenses = super().create(vals_list)
        for expense in expenses:
            if expense.funding == 'posted' and not expense.is_opening and not self.env.su:
                raise AccessError(self.env._("Expenses already in the books are brought in with the import."))
            expense.sudo().name = self.env['ir.sequence'].with_company(expense.company_id).next_by_code(
                'ncollection.construction.expense') or '/'
        return expenses

    def write(self, vals):
        if not self.env.su and (vals.get('funding') == 'posted' or 'is_opening' in vals):
            raise AccessError(self.env._("Expenses already in the books are brought in with the import."))
        return super().write(vals)

    def _approval_amount(self):
        return self.amount_total

    def _check_ready(self):
        if not self.line_ids or self.currency_id.compare_amounts(self.amount_total, 0.0) <= 0:
            raise UserError(self.env._("Add what was paid for."))
        if self.funding == 'custody':
            self.custody_id.sudo()._construction_lock()
            if self.custody_id.state != 'approved':
                raise UserError(self.env._("This custody is not open."))
            if self.currency_id.compare_amounts(self.amount_total, self.custody_id.balance) > 0:
                raise UserError(self.env._("Custody %(name)s holds only %(balance)s.", name=self.custody_id.name,
                                           balance=self.currency_id.format(self.custody_id.balance)))

    def _before_approved(self):
        self._check_ready()
        if self.funding == 'posted':
            return
        policy = self.env['ncollection.construction.policy']._for(self.company_id, self.date, 'site_cost_account_id')
        analytic = {str(self.project_id.account_id.id): 100.0} if self.project_id.account_id else False
        Posting = self.env['ncollection.construction.posting']
        if self.funding == 'vendor':
            event = Posting._claim(self, 'bill')
            bill = self.env['account.move'].with_company(self.company_id).create({
                'move_type': 'in_invoice', 'partner_id': self.partner_id.id, 'invoice_date': self.date,
                'date': self.date,
                'ref': self.reference or self.name, 'invoice_origin': self.name, 'currency_id': self.currency_id.id,
                'invoice_line_ids': [Command.create({
                    'name': line.name, 'quantity': 1.0, 'price_unit': line.amount,
                    'tax_ids': [Command.set(line.tax_ids.ids)],
                    'account_id': (line.account_id or policy.site_cost_account_id).id,
                    'analytic_distribution': analytic}) for line in self.line_ids]})
            event.move_id = bill
            self.move_id = bill
            return
        lines = [Command.create({
            'name': line.name, 'account_id': (line.account_id or policy.site_cost_account_id).id,
            'debit': line._untaxed(),
            'credit': 0.0, 'tax_ids': [Command.set(line.tax_ids.ids)], 'analytic_distribution': analytic,
            'partner_id': self.partner_id.id}) for line in self.line_ids]
        account = self.env['ncollection.construction.policy']._for(self.company_id, self.date,
                                                                   'custody_account_id').custody_account_id
        lines.append(Command.create({'name': self.title, 'account_id': account.id, 'debit': 0.0,
                                     'credit': self.amount_total,
                                     'partner_id': self.custody_id.partner_id.id, 'tax_ids': [Command.clear()]}))
        self.move_id = Posting._post_entry(self, 'expense', policy.journal_id, self.date, lines)

    def _after_approved(self):
        if self.funding == 'custody':
            self.custody_id._reconcile()

    def _before_cancel(self):
        if self.state != 'approved':
            return
        if self.funding == 'posted':
            raise UserError(self.env._("This expense explains an entry that is already in the books."))
        if self.funding == 'custody' and self.custody_id.state == 'closed':
            raise UserError(self.env._("The custody is closed."))
        if self.funding == 'vendor' and self.move_id.payment_state not in (False, 'not_paid'):
            raise UserError(self.env._("The bill was already paid."))
        self.env['ncollection.construction.posting']._reverse_entry(self,
                                                                    'bill' if self.funding == 'vendor' else 'expense')

    def _nc_print_kind_label(self):
        return self.env._('Custody settlement') if self.funding == 'custody' else self.env._('Site expense')


class ConstructionExpenseLine(models.Model):
    _name = 'ncollection.construction.expense.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Site expense line'
    _document_field = 'expense_id'

    expense_id = fields.Many2one('ncollection.construction.expense', required=True, index=True, ondelete='cascade')
    project_id = fields.Many2one(related='expense_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='expense_id.company_id', store=True)
    currency_id = fields.Many2one(related='expense_id.currency_id')
    state = fields.Selection(related='expense_id.state', store=True)
    date = fields.Date(related='expense_id.date', store=True)
    name = fields.Char(string='Description', required=True)
    kind = fields.Selection(COST_TYPES, string='Cost type', required=True, default='other')
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item', index=True, ondelete='restrict',
                              domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    account_id = fields.Many2one('account.account', groups='ncollection_construction.group_accountant',
                                 help="Empty: the site cost account of the accounting policy.")
    amount = fields.Monetary(required=True)
    tax_ids = fields.Many2many('account.tax', string='Taxes',
                               domain="[('type_tax_use', '=', 'purchase'), ('company_id', 'parent_of', company_id)]")

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'The amount must be positive.')

    def _untaxed(self):
        self.ensure_one()
        return self.tax_ids.compute_all(self.amount, self.currency_id, 1.0,
                                        partner=self.expense_id.partner_id)['total_excluded'] \
            if self.tax_ids else self.amount

    @api.constrains('item_id', 'expense_id')
    def _check_item(self):
        for line in self.filtered('item_id'):
            if line.item_id.project_id != line.project_id:
                raise ValidationError(self.env._("%s belongs to another project.", line.item_id.display_name))
