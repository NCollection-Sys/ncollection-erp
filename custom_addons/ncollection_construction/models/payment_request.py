# -*- coding: utf-8 -*-
"""Permission to pay. It pays nothing itself: the money leaves through Odoo's own payment, for no more than what is
still owed and not already promised to another request."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

KINDS = [('supplier', 'Supplier'), ('subcontract', 'Subcontractor'), ('employee', 'Employee'), ('site', 'Site'),
         ('advance', 'Advance'), ('settlement', 'Settlement')]


class ConstructionPaymentRequest(models.Model):
    _name = 'ncollection.construction.payment.request'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Payment request'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    kind = fields.Selection(KINDS, required=True, default='supplier')
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True)
    partner_id = fields.Many2one('res.partner', string='Pay to', required=True, index=True, ondelete='restrict')
    date = fields.Date(default=fields.Date.context_today, required=True)
    due_date = fields.Date()
    purpose = fields.Char(required=True)
    contract_id = fields.Many2one('ncollection.construction.contract', string='Subcontract', ondelete='restrict',
                                  domain="[('project_id', '=', project_id), ('direction', '=', 'subcontract')]")
    certificate_id = fields.Many2one(
        'ncollection.construction.certificate', ondelete='restrict',
        domain="[('project_id', '=', project_id), ('direction', '=', 'subcontract'), ('state', '=', 'approved')]")
    expense_id = fields.Many2one('ncollection.construction.expense', ondelete='restrict',
                                 domain="[('project_id', '=', project_id), ('funding', '=', 'vendor'), "
                                        "('state', '=', 'approved')]")
    custody_id = fields.Many2one('ncollection.construction.custody', ondelete='restrict',
                                 domain="[('project_id', '=', project_id), ('state', '=', 'approved')]")
    move_id = fields.Many2one('account.move', string='Vendor bill', ondelete='restrict',
                              domain="[('move_type', '=', 'in_invoice'), ('company_id', '=', company_id), "
                                     "('state', '=', 'posted')]")
    bill_id = fields.Many2one('account.move', string='Bill to pay', compute='_compute_bill', compute_sudo=True)
    currency_id = fields.Many2one('res.currency', compute='_compute_currency', store=True)
    amount = fields.Monetary(required=True)
    residual_amount = fields.Monetary(string='Still owed', compute='_compute_residual', compute_sudo=True)
    promised_amount = fields.Monetary(string='On other requests', compute='_compute_residual', compute_sudo=True)
    payment_ids = fields.Many2many('account.payment', 'nc_construction_request_payment_rel', 'request_id',
                                   'payment_id',
                                   readonly=True, copy=False)
    paid_amount = fields.Monetary(compute='_compute_paid', compute_sudo=True)
    is_opening = fields.Boolean(string='Opening history', readonly=True, copy=False)
    opening_paid = fields.Boolean(string='Paid before this system', readonly=True, copy=False)
    status = fields.Selection([('open', 'To pay'), ('partial', 'Partly paid'), ('paid', 'Paid')],
                              string='Payment status',
                              compute='_compute_paid', compute_sudo=True)

    _amount_positive = models.Constraint('CHECK(amount > 0)', 'The amount must be positive.')
    _nc_report = 'ncollection_construction.report_payment_request'

    @api.depends('move_id', 'certificate_id.move_id', 'expense_id.move_id')
    def _compute_bill(self):
        for request in self:
            request.bill_id = request.move_id or request.certificate_id.move_id or request.expense_id.move_id

    @api.depends('move_id', 'certificate_id', 'expense_id', 'company_id')
    def _compute_currency(self):
        for request in self:
            request.currency_id = request.sudo().bill_id.currency_id or request.certificate_id.currency_id \
                or request.company_id.currency_id

    def _siblings(self):
        """Other requests that already promise money for the same debt."""
        self.ensure_one()
        source = [('bill_id', '=', 0)]
        if self.custody_id:
            source = [('custody_id', '=', self.custody_id.id)]
        elif self.bill_id:
            bill = self.bill_id.id
            source = ['|', '|', ('move_id', '=', bill), ('certificate_id.move_id', '=', bill),
                      ('expense_id.move_id', '=', bill)]
        else:
            return self.browse()
        return self.sudo().search(source + [('state', 'in', ('submitted', 'approved')),
                                            ('id', '!=', self._origin.id or 0)])

    @api.depends('bill_id', 'custody_id', 'amount', 'state')
    def _compute_residual(self):
        for request in self:
            others = request._siblings()
            request.promised_amount = sum(max(o.amount - o.paid_amount, 0.0) for o in others if not o.opening_paid)
            if request.custody_id:
                request.residual_amount = request.custody_id.amount - request.custody_id.disbursed_amount
            else:
                request.residual_amount = request.bill_id.amount_residual if request.bill_id.state == 'posted' else 0.0

    @api.depends('payment_ids.state', 'amount', 'opening_paid')
    def _compute_paid(self):
        for request in self:
            paid = sum(request.payment_ids.filtered(lambda p: p.state in ('in_process', 'paid')).mapped('amount'))
            request.paid_amount = request.amount if request.opening_paid else paid
            compare = request.currency_id.compare_amounts(request.paid_amount,
                                                          request.amount) if request.currency_id else -1
            request.status = 'paid' if compare >= 0 else 'partial' if request.paid_amount else 'open'

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        for request in requests:
            request.sudo().name = self.env['ir.sequence'].with_company(request.company_id).next_by_code(
                'ncollection.construction.payment.request') or '/'
        return requests

    @api.onchange('certificate_id', 'expense_id', 'custody_id', 'move_id')
    def _onchange_source(self):
        source = self.certificate_id or self.expense_id or self.custody_id or self.move_id
        if source:
            self.partner_id = source.partner_id
            self.contract_id = self.certificate_id.contract_id or self.contract_id
            self.amount = max(self.residual_amount - self.promised_amount, 0.0)
            if self.certificate_id:         # its own part of a bill it shares with others
                self.amount = min(self.amount, max(self.certificate_id.sudo().due_amount, 0.0))

    @api.constrains('kind', 'project_id', 'partner_id', 'contract_id', 'certificate_id', 'expense_id', 'custody_id',
                    'move_id')
    def _check_source(self):
        """The beneficiary, the company and the project are the source's own. A customer is never paid by mistake."""
        for request in self.sudo():
            if len([s for s in (request.certificate_id, request.expense_id, request.custody_id,
                                request.move_id) if s]) > 1:
                raise ValidationError(self.env._("Choose one source to pay."))
            for source in (request.contract_id, request.certificate_id, request.expense_id, request.custody_id):
                if source and source.project_id != request.project_id:
                    raise ValidationError(self.env._("%s belongs to another project.", source.display_name))
                if source and source.partner_id.commercial_partner_id != request.partner_id.commercial_partner_id:
                    raise ValidationError(self.env._("%s is not for this beneficiary.", source.display_name))
            bill = request.move_id
            if bill and (bill.company_id != request.company_id or bill.move_type != 'in_invoice'):
                raise ValidationError(self.env._("Choose a vendor bill of %s.", request.company_id.name))
            if bill and bill.commercial_partner_id != request.partner_id.commercial_partner_id:
                raise ValidationError(self.env._("%s is not for this beneficiary.", bill.display_name))
            if (request.contract_id or request.certificate_id) and 'owner' in (
                    request.contract_id.direction, request.certificate_id.direction):
                raise ValidationError(self.env._("An owner contract is collected, not paid."))
            needs = {'supplier': request.move_id or request.expense_id,
                     'subcontract': request.certificate_id or request.move_id,
                     'employee': request.expense_id or request.move_id or request.custody_id,
                     'site': request.custody_id,
                     'advance': request.certificate_id or request.custody_id,
                     'settlement': request.certificate_id or request.expense_id or request.move_id}
            if not needs[request.kind]:
                raise ValidationError({
                    'supplier': self.env._("A supplier request needs a vendor bill or a site expense."),
                    'subcontract': self.env._("A subcontractor request needs a certificate or its bill."),
                    'employee': self.env._("An employee request needs an expense, a bill or a custody."),
                    'site': self.env._("A site request needs a custody."),
                    'advance': self.env._("An advance request needs an advance certificate or a custody."),
                    'settlement': self.env._("A settlement request needs the document it settles.")}[request.kind])
            if request.kind == 'advance' and request.certificate_id and request.certificate_id.kind != 'advance':
                raise ValidationError(self.env._("Choose an advance certificate."))

    def _approval_amount(self):
        return self.currency_id._convert(self.amount, self.company_id.currency_id, self.company_id, self.date)

    def _check_ready(self):
        if self.opening_paid:
            raise UserError(self.env._("This request was paid before this system."))
        self.sudo()._check_residual()

    def _check_residual(self):
        self.ensure_one()
        source = self.certificate_id.contract_id | self.contract_id
        source._construction_lock()
        self.custody_id._construction_lock()
        shared = self.bill_id.nc_certificate_ids
        undone = (self.certificate_id | shared).filtered(lambda c: c.reversed_by_id or c.reversal_of_id)
        if shared - undone and self.certificate_id not in undone:
            # the rest of a shared bill is still owed, once the credit note of the undone part is matched with it
            undone = undone.filtered(lambda c: c.reversed_by_id.move_id.state != 'posted'
                                     or c.reversed_by_id.move_id.amount_residual)
        for certificate in undone:
            raise UserError(self.env._("%s was reversed, so nothing is paid on it.", certificate.name))
        if self.bill_id:        # the debt itself: every request on one bill waits here
            if self.bill_id.move_type != 'in_invoice':
                raise UserError(self.env._("Choose a vendor bill of %s.", self.company_id.name))
            self.env['ncollection.construction.posting']._touch(self.bill_id)
        elif not self.custody_id:
            raise UserError(self.env._("Make the bill of this document first."))
        if self.bill_id and self.bill_id.state != 'posted':
            raise UserError(self.env._("The accountant has not posted the bill yet."))
        others = self._siblings()
        # a FOR UPDATE does not conflict between two snapshots; touching the rows that hold the promise does
        (others | self)._construction_lock()
        free = self.residual_amount - self.promised_amount
        if self.currency_id.compare_amounts(self.amount - self.paid_amount, free) > 0:
            raise UserError(self.env._(
                "Only %(free)s can still be authorised: %(owed)s is owed and %(promised)s is on other "
                "requests.", free=self.currency_id.format(max(free, 0.0)),
                owed=self.currency_id.format(self.residual_amount),
                promised=self.currency_id.format(self.promised_amount)))

    def _before_approved(self):
        self._check_residual()

    def _before_cancel(self):
        if self.paid_amount:
            raise UserError(self.env._("This request was already paid. Reverse the payment in Accounting."))

    def action_pay(self):
        self.ensure_one()
        self._require_group('accountant')
        return {'type': 'ir.actions.act_window', 'res_model': 'ncollection.construction.pay.wizard',
                'view_mode': 'form',
                'target': 'new', 'name': self.env._('Pay'), 'context': {
                    'default_request_id': self.id, 'default_operation': 'request',
                    'default_amount': self.amount - self.paid_amount}}

    def _pay(self, amount, journal, date):
        """The native payment, reconciled with the bill by Odoo's own register-payment."""
        self._construction_lock()
        if self.state != 'approved' or self.opening_paid:
            raise UserError(self.env._("Only an approved request is paid."))
        if amount <= 0 or self.currency_id.compare_amounts(amount, self.amount - self.paid_amount) > 0:
            raise UserError(self.env._("The request allows %s more.",
                                       self.currency_id.format(self.amount - self.paid_amount)))
        self._check_residual()
        if journal.company_id != self.company_id or journal.type not in ('bank', 'cash'):
            raise UserError(self.env._("Choose a bank or cash journal of %s.", self.company_id.name))
        if self.custody_id:
            if self.currency_id.compare_amounts(amount, self.custody_id.amount):
                raise UserError(self.env._("A custody is paid out in full."))
            payment = self.custody_id._disburse(journal, date)
        else:
            register = self.env['account.payment.register'].with_company(self.company_id).with_context(
                active_model='account.move', active_ids=self.bill_id.ids).create({
                    'payment_date': date, 'journal_id': journal.id, 'amount': amount,
                    'currency_id': self.currency_id.id,
                    'payment_difference_handling': 'open', 'communication': self.name})
            payment = register._create_payments()
        self.payment_ids = [(4, payment.id)]
        self.message_post(body=self.env._("Paid: %s", payment._get_html_link()))
        return payment

    def write(self, vals):
        if not self.env.su and {'payment_ids', 'is_opening', 'opening_paid'} & set(vals):
            raise UserError(self.env._("The status changes only through its own buttons."))
        return super().write(vals)

    def action_open_payments(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_window', 'res_model': 'account.payment', 'name': self.env._('Payments'),
                'view_mode': 'list,form', 'domain': [('id', 'in', self.sudo().payment_ids.ids)]}

    def _nc_print_kind_label(self):
        return self.env._('Payment request')
