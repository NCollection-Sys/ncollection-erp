# -*- coding: utf-8 -*-
"""Payment certificates (IPC) of an owner contract or of a subcontract.

QUANTITIES. A line certifies a quantity of ONE work item, never more than was accepted on site and not certified yet
(``boq.item.available_qty``), at the price in force on the certificate's date. Previous and cumulative are read from
the approved certificates, frozen on the line when it is approved.

MONEY. Gross value; less retention, advance recovery and other deductions; plus tax. Retention and advance never touch
revenue or cost: they move to balances of their own and come back from there.

    kind        what it claims                         what the invoice posts
    progress    measured work                          work, minus retention, minus advance recovery, minus deductions
    advance     the agreed advance                     the advance balance
    retention   part of the retention still held       the retention balance (no new revenue, no new cost)

A correction takes part of a certified quantity back, at the price it was certified at. A certificate worth less than
nothing gives a credit note.

One certificate is on one invoice; several certificates of one contract may share it. ``move_id`` is written under the
contract's lock, and the invoice carries a database-unique event key, so a double click or two users at once get
the same document back."""
import json

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

from .contract import MOVE_TYPES, qty_gt

CERTIFICATE_KINDS = [('progress', 'Work done'), ('advance', 'Advance payment'), ('retention', 'Retention release')]
DEDUCTIONS = [('settlement', 'Settlement deduction'), ('penalty', 'Penalty'), ('material', 'Materials we supplied'),
              ('other', 'Other')]


class ConstructionCertificate(models.Model):
    _name = 'ncollection.construction.certificate'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Payment certificate'
    _order = 'contract_id, number desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    number = fields.Integer(string='Certificate no.', readonly=True, copy=False)
    kind = fields.Selection(CERTIFICATE_KINDS, required=True, default='progress')
    is_final = fields.Boolean(string='Final account', help="Approving it completes the contract: no more work is "
                                                           "measured, varied or certified on it.")
    is_correction = fields.Boolean(string='Correction', help="Its quantities may be negative: part of what was "
                                                             "certified before is taken back.")
    is_opening = fields.Boolean(string='Opening history', readonly=True, copy=False,
                                help="Certified before this system: it counts in the quantities and is "
                                     "never invoiced again.")
    contract_id = fields.Many2one('ncollection.construction.contract', required=True, index=True, ondelete='restrict',
                                  domain=[('state', 'in', ('approved', 'completed'))])
    direction = fields.Selection(related='contract_id.direction', store=True, index=True)
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True, index=True)
    partner_id = fields.Many2one(related='contract_id.partner_id', store=True, index=True)
    currency_id = fields.Many2one(related='contract_id.currency_id', store=True)
    certify_by = fields.Selection(related='contract_id.certify_by')
    date_from = fields.Date(string='Period from')
    date = fields.Date(string='Period to', required=True, default=fields.Date.context_today)
    line_ids = fields.One2many('ncollection.construction.certificate.line', 'certificate_id')
    deduction_ids = fields.One2many('ncollection.construction.certificate.deduction', 'certificate_id')
    claim_amount = fields.Monetary(string='Amount claimed', copy=False, groups='ncollection_construction.group_price')
    tax_ids = fields.Many2many('account.tax', compute='_compute_taxes', store=True, readonly=False, string='Taxes',
                               domain="[('company_id', 'parent_of', company_id)]")
    retention_percent = fields.Float(string='Retention %', compute='_compute_retention', store=True, readonly=False)
    advance_tax_ids = fields.Many2many(
        'account.tax', 'nc_construction_certificate_advance_tax_rel', 'certificate_id', 'tax_id',
        string='Taxes of the advance', compute='_compute_advance_taxes', store=True,
        help="The tax already invoiced with the advance comes off with it.")
    advance_amount = fields.Monetary(string='Advance recovered', compute='_compute_advance', store=True,
                                     readonly=False,
                                     copy=False, groups='ncollection_construction.group_price')

    # the position of the contract as this certificate was signed: later work or variations never rewrite it
    signed_contract_amount = fields.Monetary(string='Contract value at signature', readonly=True, copy=False,
                                             groups='ncollection_construction.group_price')
    price_gap = fields.Monetary(readonly=True, copy=False, groups='ncollection_construction.group_price',
                                help="Work certified at the price of its date while the contract already has another.")
    priced_boq_id = fields.Many2one('ncollection.construction.boq', readonly=True, copy=False)
    opening_retention = fields.Monetary(string='Retention held before', readonly=True, copy=False,
                                        groups='ncollection_construction.group_price')
    opening_advance = fields.Monetary(string='Advance to recover from before', readonly=True, copy=False,
                                      groups='ncollection_construction.group_price')
    opening_measurement_id = fields.Many2one('ncollection.construction.measurement', readonly=True, copy=False)
    signed_before_amount = fields.Monetary(string='Certified before', readonly=True, copy=False,
                                           groups='ncollection_construction.group_price')

    gross_amount = fields.Monetary(string='Work value', compute='_compute_amounts', store=True,
                                   groups='ncollection_construction.group_price')
    retention_amount = fields.Monetary(string='Retention', compute='_compute_amounts', store=True,
                                       groups='ncollection_construction.group_price')
    deduction_amount = fields.Monetary(string='Other deductions', compute='_compute_amounts', store=True,
                                       groups='ncollection_construction.group_price')
    tax_amount = fields.Monetary(string='Tax', compute='_compute_amounts', store=True,
                                 groups='ncollection_construction.group_price')
    net_amount = fields.Monetary(string='Net due', compute='_compute_amounts', store=True,
                                 groups='ncollection_construction.group_price')
    move_id = fields.Many2one('account.move', string='Invoice', readonly=True, copy=False, index='btree_not_null')
    move_state = fields.Selection(related='move_id.state', string='Invoice status')
    payment_state = fields.Selection(related='move_id.payment_state')
    paid_amount = fields.Monetary(compute='_compute_paid', compute_sudo=True,
                                  groups='ncollection_construction.group_price')
    recovered_amount = fields.Monetary(string='Recovered', compute='_compute_recovered', compute_sudo=True,
                                       groups='ncollection_construction.group_price',
                                       help="The oldest advance is recovered first.")
    unrecovered_amount = fields.Monetary(string='Still to recover', compute='_compute_recovered', compute_sudo=True,
                                         groups='ncollection_construction.group_price')
    due_amount = fields.Monetary(string='Still to pay', compute='_compute_paid', compute_sudo=True,
                                 groups='ncollection_construction.group_price')
    reversal_of_id = fields.Many2one('ncollection.construction.certificate', string='Reverses', readonly=True,
                                     copy=False)
    reversed_by_id = fields.Many2one('ncollection.construction.certificate', string='Reversed by', readonly=True,
                                     copy=False)
    note = fields.Text()

    _number_unique = models.UniqueIndex('(contract_id, number) WHERE number > 0',
                                        'This certificate number already exists.')
    _nc_report = 'ncollection_construction.report_certificate'

    # ------------------------------------------------------------------ amounts
    @api.depends('contract_id', 'kind')
    def _compute_retention(self):
        for certificate in self:
            held = certificate.kind == 'progress'
            certificate.retention_percent = certificate.contract_id.retention_percent if held else 0.0

    @api.depends('contract_id', 'kind')
    def _compute_taxes(self):
        for certificate in self:
            contract = certificate.contract_id
            taxed = certificate.kind == 'progress' or certificate.kind == 'advance' and contract \
                and certificate._advance_taxable()
            certificate.tax_ids = contract.tax_ids if taxed else False

    def _advance_taxable(self):
        return self.env['ncollection.construction.policy'].sudo().search([
            ('company_id', '=', self.contract_id.company_id.id), ('state', '=', 'approved'),
            ('effective_date', '<=', self.date or fields.Date.context_today(self))],
            order='effective_date desc', limit=1).advance_taxable

    def _live_advances(self):
        return self.contract_id.sudo().certificate_ids.filtered(
            lambda c: c.kind == 'advance' and c.state == 'approved' and not c.reversal_of_id and not c.reversed_by_id)

    @api.depends('contract_id', 'kind', 'advance_amount', 'reversal_of_id')
    def _compute_advance_taxes(self):
        for certificate in self:
            taxes = self.env['account.tax']
            if certificate.reversal_of_id:
                taxes = certificate.reversal_of_id.advance_tax_ids
            elif certificate.kind == 'progress' and certificate.advance_amount:
                advances = certificate._live_advances()
                if advances:
                    taxes = advances[:1].tax_ids
                elif certificate._advance_taxable():        # brought in with the opening balances
                    taxes = certificate.contract_id.tax_ids
            certificate.advance_tax_ids = taxes

    @api.depends('line_ids.amount', 'contract_id', 'kind')
    def _compute_advance(self):
        for certificate in self:
            if certificate.kind != 'progress' or certificate.is_opening or certificate.reversal_of_id:
                certificate.advance_amount = certificate.advance_amount if certificate.kind == 'progress' else 0.0
                continue
            certificate.advance_amount = certificate._usual_advance()

    def _usual_advance(self):
        contract = self.contract_id.sudo()
        share = sum(self.line_ids.mapped('amount')) * contract.advance_recovery_percent / 100.0
        return max(min(self.currency_id.round(share), contract.advance_balance), 0.0) if self.currency_id else 0.0

    @api.depends('line_ids.amount', 'deduction_ids.amount', 'deduction_ids.reduces_tax', 'retention_percent',
                 'tax_ids', 'advance_tax_ids', 'advance_amount', 'claim_amount', 'kind')
    def _compute_amounts(self):
        for certificate in self:
            currency = certificate.currency_id or self.env.company.currency_id
            work = certificate.kind == 'progress'
            certificate.gross_amount = sum(certificate.line_ids.mapped('amount')) if work else 0.0
            certificate.retention_amount = currency.round(
                certificate.gross_amount * certificate.retention_percent / 100.0)
            certificate.deduction_amount = sum(certificate.deduction_ids.mapped('amount')) if work else 0.0
            # tax follows the lines exactly as the invoice will compute them
            bases = [(line.amount, certificate.tax_ids) for line in certificate.line_ids] if work \
                else [(certificate.claim_amount, certificate.tax_ids)]
            bases += [(-d.amount, certificate.tax_ids) for d in certificate.deduction_ids if d.reduces_tax and work]
            if work and certificate.advance_amount:
                bases.append((-certificate.advance_amount, certificate.advance_tax_ids))
            certificate.tax_amount = certificate._tax_totals(bases)
            start = certificate.gross_amount if work else certificate.claim_amount
            certificate.net_amount = start - certificate.retention_amount - certificate.advance_amount \
                - certificate.deduction_amount + certificate.tax_amount \
                - certificate._included_tax(bases)

    def _tax_details(self, bases):
        """The company's own tax engine and rounding method, on the certificate's lines."""
        self.ensure_one()
        Tax = self.env['account.tax']
        rows = [Tax._prepare_base_line_for_taxes_computation(
            None, id=index, price_unit=amount, quantity=1.0, tax_ids=taxes._origin or taxes,
            currency_id=self.currency_id,
            partner_id=self.partner_id, sign=1, special_mode=False) for index,
            (amount, taxes) in enumerate(bases) if amount]
        if not rows or not self.currency_id:
            return False
        Tax._add_tax_details_in_base_lines(rows, self.company_id)
        Tax._round_base_lines_tax_details(rows, self.company_id)
        return Tax._get_tax_totals_summary(rows, self.currency_id, self.company_id)

    def _tax_totals(self, bases):
        details = self._tax_details(bases)
        return details['tax_amount_currency'] if details else 0.0

    def _included_tax(self, bases):
        """What a price-included tax takes out of the entered amounts, so the net is not taxed twice."""
        details = self._tax_details(bases)
        return self.currency_id.round(sum(a for a, _t in bases) - details['base_amount_currency']) if details else 0.0

    @api.depends('move_id.amount_residual', 'move_id.state')
    def _compute_paid(self):
        for certificate in self:
            move = certificate.move_id.filtered(lambda m: m.state == 'posted')
            certificate.due_amount = certificate._share_of(move, move.amount_residual)
            certificate.paid_amount = certificate._share_of(
                move, move.amount_total - move.amount_residual - sum(move.sudo()._nc_foreign_credits().values()))

    def _share_of(self, move, amount):
        """This certificate's part of a figure of its invoice. Several on one invoice share it by their net value; the
        parts always add up to the figure."""
        mates = move.sudo().nc_certificate_ids.sorted('number')
        whole = sum(mates.mapped('net_amount'))
        if len(mates) < 2 or not whole:
            return amount
        before = sum(mates.filtered(lambda c: c.number < self.number).mapped('net_amount'))
        part, money = self.net_amount, self.currency_id
        return money.round(amount * (before + part) / whole) - money.round(amount * before / whole)

    @api.depends('contract_id', 'kind', 'state', 'claim_amount', 'reversed_by_id')
    def _compute_recovered(self):
        for contract, certificates in self.grouped('contract_id').items():
            taken = {}
            for row in contract._advance_ledger():
                taken[row['advance']] = taken.get(row['advance'], 0.0) + row['amount']
            for certificate in certificates:
                live = certificate.kind == 'advance' and certificate.state == 'approved' \
                    and not certificate.reversal_of_id and not certificate.reversed_by_id
                certificate.recovered_amount = taken.get(certificate._origin, 0.0) if live else 0.0
                certificate.unrecovered_amount = certificate.claim_amount - certificate.recovered_amount if live \
                    else 0.0

    # ------------------------------------------------------------------ create
    @api.model_create_multi
    def create(self, vals_list):
        certificates = super().create(vals_list)
        for certificate in certificates.sudo():
            contract = certificate.contract_id
            others = self.sudo().search([('contract_id', '=', contract.id), ('id', '!=', certificate.id)])
            certificate.number = max(others.mapped('number') or [0]) + 1
            certificate.name = '%s/%s%02d' % (contract.name, {'advance': 'ADV', 'retention': 'RET'}.get(
                certificate.kind, 'IPC'), certificate.number)
        return certificates

    @api.constrains('claim_amount', 'advance_amount')
    def _check_amounts(self):
        for certificate in self:
            if not certificate.reversal_of_id and (certificate.claim_amount < 0 or certificate.advance_amount < 0):
                raise ValidationError(self.env._("Amounts are entered as positive figures."))

    @api.constrains('contract_id', 'kind')
    def _check_one_open(self):
        """An option of the company. The balances do not depend on it: they are protected by locks."""
        for doc in self.sudo().filtered(lambda d: d.company_id.nc_construction_one_open and d.kind == 'progress'
                                        and not d.is_opening and not d.reversal_of_id):
            other = self.sudo().search([
                ('contract_id', '=', doc.contract_id.id), ('kind', '=', 'progress'), ('is_opening', '=', False),
                ('state', 'in', ('draft', 'submitted', 'rejected')), ('reversal_of_id', '=', False),
                ('id', '!=', doc.id)], limit=1)
            if other:
                raise ValidationError(self.env._("Finish %s first: a contract has one open certificate at a time.",
                                                 other.name))

    @api.onchange('kind', 'contract_id')
    def _onchange_kind(self):
        """What is left to claim, as a proposal."""
        contract = self.contract_id.sudo()
        if self.kind == 'retention':
            self.claim_amount = max(contract.retention_balance, 0.0)
        elif self.kind == 'advance':
            self.claim_amount = max(contract.advance_amount - contract._advance_claimed(), 0.0)

    def action_load_available(self):
        """Bring in everything accepted on site and not certified yet."""
        for certificate in self:
            certificate._require_editable()
            present = certificate.line_ids.filtered(lambda x: not x.is_adjustment).item_id
            items = self.env['ncollection.construction.boq.item'].search(
                [('contract_id', '=', certificate.contract_id.id), ('id', 'not in', present.ids)])
            certificate.line_ids = [Command.create({'item_id': item.id, 'quantity': item.available_qty})
                                    for item in items if qty_gt(item.uom_id, item.available_qty, 0.0)]

    # ------------------------------------------------------------------ workflow
    def _approval_amount(self):
        this = self.sudo()
        return this.currency_id._convert(this.net_amount, this.company_id.currency_id, this.company_id, this.date)

    def _check_ready(self):
        contract = self.contract_id
        # a completed contract still settles its money: retention, an advance, or the reversal of a certificate
        contract._require_open(completed=self.kind != 'progress' or bool(self.reversal_of_id))
        if self.kind == 'progress' and not self.line_ids:
            raise UserError(self.env._("Add the work to certify."))
        if self.kind != 'progress' and self.sudo().claim_amount <= 0 and not self.reversal_of_id:
            raise UserError(self.env._("Enter the amount claimed."))
        if self.kind != 'progress' and (self.line_ids or self.deduction_ids):
            raise UserError(self.env._("Work and deductions belong on a progress certificate."))
        self.sudo()._refresh()
        self.sudo()._check_balances()

    def _refresh(self):
        """The price of the date and what is certified before it, as they are now: that is what gets signed."""
        if self.kind != 'progress':
            return
        if self.reversal_of_id:         # its prices are its original's, its quantities are read today
            for line in self.line_ids:
                line.write({'previous_qty': line.item_id.certified_qty, 'approved_qty': line.item_id.planned_qty})
            return
        advance = self.advance_amount
        chosen = self.currency_id.compare_amounts(advance, self._usual_advance())
        prices = self.line_ids._prices()
        now = [(line, line.item_id.certified_qty, line.item_id.planned_qty) for line in self.line_ids]
        for line, before, planned in now:
            line.write({'previous_qty': before, 'approved_qty': planned, 'unit_price': prices[line]})
        self.line_ids._compute_amount()
        if chosen and self.currency_id.compare_amounts(advance, self.advance_amount):
            self.advance_amount = advance       # somebody entered it: it stays, or is refused below

    def _check_undo(self):
        """What rests on this certificate is undone first."""
        contract, money = self.contract_id, self.currency_id
        if self.kind == 'advance' and money.compare_amounts(self.claim_amount, contract.advance_balance) > 0:
            raise UserError(self.env._("Part of this advance was already recovered. Reverse that first."))
        if self.kind == 'progress' and money.compare_amounts(self.retention_amount, contract.retention_balance) > 0:
            raise UserError(self.env._("The retention of %s was already released. Reverse the release first.",
                                       self.name))

    def _check_balances(self):
        contract, money = self.contract_id, self.currency_id
        if self.reversal_of_id:
            self.reversal_of_id._check_undo()
            if money.compare_amounts(self.net_amount, -self.reversal_of_id.net_amount) \
                    or money.compare_amounts(self.gross_amount, -self.reversal_of_id.gross_amount):
                raise UserError(self.env._("The reversal is not the exact opposite of %s.", self.reversal_of_id.name))
            return
        if self.kind == 'retention' and money.compare_amounts(self.claim_amount, contract.retention_balance) > 0:
            raise UserError(self.env._("Only %s of retention is still held.",
                                       money.format(contract.retention_balance)))
        if self.kind == 'retention' and self.tax_ids:
            raise UserError(self.env._("A retention release carries no tax here: the tax was due with the work."))
        if self.kind == 'advance':
            claimed = contract._advance_claimed()
            if self._live_advances().filtered(lambda c: c.tax_ids != self.tax_ids):
                raise UserError(self.env._("The contract's other advance was invoiced with other taxes."))
            if money.compare_amounts(claimed + self.claim_amount, contract.advance_amount) > 0:
                raise UserError(self.env._("The contract allows an advance of %s.",
                                           money.format(contract.advance_amount)))
        if self.kind == 'progress' and not self.is_opening \
                and money.compare_amounts(self.advance_amount, contract.advance_balance) > 0:
            raise UserError(self.env._("Only %s of the advance is still to recover.",
                                       money.format(contract.advance_balance)))
        if self.kind == 'progress' and money.compare_amounts(self.net_amount, 0.0) < 0 \
                and not (self.is_correction and money.compare_amounts(self.gross_amount, 0.0) < 0):
            raise UserError(self.env._("The deductions are more than the work."))
        if self.kind == 'progress' and money.compare_amounts(contract.retention_balance + self.retention_amount,
                                                             0.0) < 0:
            raise UserError(self.env._("Part of the retention of this work was already released."))
        asked, back = {}, {}
        for line in self.line_ids.filtered(lambda x: not x.is_adjustment):
            total = back if line.quantity < 0 else asked
            total[line.item_id] = total.get(line.item_id, 0.0) + line.quantity
        self._check_corrections(asked, back)
        if self.is_final and self.kind == 'progress':
            points = contract._work_left(self, asked)
            if points:
                raise UserError(self.env._("This is the final account, and work is left:\n%s", '\n'.join(points)))
        for item, same in asked.items():
            if not self.is_opening and qty_gt(item.uom_id, same, item.available_qty):
                raise UserError(self.env._(
                    "%(item)s: %(available)s was accepted and is not certified yet, so %(asked)s cannot be certified.",
                    item=item.display_name, available=item.available_qty, asked=same))
            if qty_gt(item.uom_id, item.certified_qty + same,
                      item.planned_qty * (1 + self.company_id.nc_construction_overrun / 100.0)):
                raise UserError(self.env._("%s: more than the contract quantity.", item.display_name))

    def _check_corrections(self, asked, back):
        """Work is taken back at the price it was certified at, so never more than was certified at that price."""
        if back and not self.is_correction:
            raise UserError(self.env._(
                "%s: certified work is reduced by reversing its certificate, or on a certificate marked as a "
                "correction.", next(iter(back)).display_name))
        if back and any(not (line.note or '').strip() for line in self.line_ids if line.quantity < 0):
            raise UserError(self.env._("Write on each corrected line what the correction is for."))
        for item, quantity in back.items():
            if item in asked:
                raise UserError(self.env._("%s: certify or take back, not both on one certificate.",
                                           item.display_name))
            held = item._last_certified()[1]
            if qty_gt(item.uom_id, -quantity, held):
                raise UserError(self.env._(
                    "%(item)s: %(held)s was certified at its last price, so %(asked)s cannot be taken back at once.",
                    item=item.display_name, held=held, asked=-quantity))

    def _before_approved(self):
        contract = self.contract_id
        contract._construction_lock()
        if self.reversal_of_id and self.reversal_of_id.reversed_by_id not in (self, self.browse()):
            raise UserError(self.env._("That certificate was already reversed."))
        if self.opening_measurement_id.state == 'submitted':
            self.opening_measurement_id._before_approved()
            self.opening_measurement_id.state = 'approved'
        elif self.opening_measurement_id and self.opening_measurement_id.state != 'approved':
            raise UserError(self.env._("%s was not accepted.", self.opening_measurement_id.name))
        reviewed = self.net_amount
        self._check_ready()
        if self.currency_id.compare_amounts(reviewed, self.net_amount):
            raise UserError(self.env._("The value changed since this was sent. Reject it and send it again."))
        # work of an earlier date keeps its own price: the contract is worth that difference more or less
        self.priced_boq_id = contract.boq_id
        gap = self._price_gap_at(contract.boq_id)
        self.write({'signed_contract_amount': contract.revised_amount + gap, 'price_gap': gap,
                    'signed_before_amount': contract.certified_amount})
        self.deduction_ids._claim_sources()
        if self.reversal_of_id:
            self.reversal_of_id.reversed_by_id = self
            self.reversal_of_id.deduction_ids.source_claimed = False

    def _after_approved(self):
        result = super()._after_approved()
        if self.is_opening:
            self.env['ncollection.construction.recognition']._opening_confirmed(self.contract_id)
        if self.is_final and self.kind == 'progress' and not self.reversal_of_id:
            self.contract_id._complete(self.env._("Final account %s approved.", self.name))
        elif self.reversal_of_id.is_final and self.contract_id.state == 'completed':
            self.contract_id._reopen(self.env._("Final account %s reversed.", self.reversal_of_id.name))
        return result

    def _price_gap_at(self, boq):
        """What the lines were certified for, less what ``boq`` would pay for the same quantities."""
        prices = {row.item_id: row.unit_price for row in boq.line_ids if row.item_id}
        return sum(self.currency_id.round(line.quantity * (line.unit_price - prices.get(
            line.item_id, line.unit_price))) for line in self.line_ids
            if not line.is_adjustment and not self.is_opening)

    def _before_cancel(self):
        if self.state == 'approved':
            raise UserError(self.env._("An approved certificate is undone by a reversal."))
        if self.opening_measurement_id:
            self.opening_measurement_id.state = 'cancelled'

    def _is_settled_without_invoice(self):
        """An uninvoiced certificate and its reversal cancel out: neither waits for an invoice."""
        other = self.reversal_of_id or self.reversed_by_id
        return bool(other) and not (self | other).move_id.filtered(lambda m: m.state != 'cancel')

    def action_reverse(self):
        self.ensure_one()
        self.check_access('write')
        self._require_group('manager', 'accountant')
        origin = self.sudo()
        origin.contract_id._construction_lock()
        if origin.state != 'approved' or origin.reversal_of_id or origin.reversed_by_id or origin.is_opening:
            raise UserError(self.env._("This certificate cannot be reversed."))
        later = origin.contract_id.certificate_ids.filtered(
            lambda c: c.reversal_of_id == origin and c.state not in ('cancelled',))
        if later:
            raise UserError(self.env._("A reversal already exists."))
        origin._check_undo()
        new = origin.create({
            'contract_id': origin.contract_id.id, 'kind': origin.kind, 'date': fields.Date.context_today(self),
            'reversal_of_id': origin.id, 'claim_amount': -origin.claim_amount,
            'note': self.env._("Reversal of %s", origin.name),
            'line_ids': [Command.create({
                'item_id': line.item_id.id, 'quantity': -line.quantity, 'is_adjustment': line.is_adjustment,
                'manual_amount': -line.manual_amount, 'unit_price': line.unit_price, 'note': line.note,
                'reversal_line_id': line.id})
                for line in origin.line_ids],
            'deduction_ids': [Command.create({
                'kind': d.kind, 'name': d.name, 'amount': -d.amount, 'reduces_tax': d.reduces_tax,
                'account_id': d.account_id.id}) for d in origin.deduction_ids]})
        new.write({'retention_percent': origin.retention_percent, 'tax_ids': [Command.set(origin.tax_ids.ids)],
                   'advance_amount': -origin.advance_amount})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id, 'view_mode': 'form'}

    # ------------------------------------------------------------------ invoice
    def action_create_invoice(self):
        """The standard customer invoice or vendor bill of this certificate, as a DRAFT the accountant posts."""
        self._require_group('accountant')
        for certificate in self:
            certificate.check_access('read')
            certificate.sudo()._create_invoice()
        return self.action_open_invoice()

    def action_create_joint_invoice(self):
        """One invoice for the selected certificates of one contract, still item by item."""
        self._require_group('accountant')
        self.check_access('read')
        self.sudo()._create_invoice()
        return self.action_open_invoice()

    def _check_invoiceable(self):
        if self.is_opening:
            raise UserError(self.env._("Opening history is already in the books; it is not invoiced again."))
        if self.state != 'approved':
            raise UserError(self.env._("Approve the certificate first."))
        if self._is_settled_without_invoice():
            raise UserError(self.env._("This certificate was reversed before it was invoiced."))
        if self.reversal_of_id and self.reversal_of_id.move_id.state != 'posted':
            raise UserError(self.env._("Post or cancel the invoice of %s first.", self.reversal_of_id.name))
        self._check_sources_posted()

    def _check_joint(self):
        """Certificates that may share an invoice. Each keeps its own accounting event and its own signature."""
        if len(self.contract_id) != 1:
            raise UserError(self.env._("One invoice takes the certificates of one contract."))
        for certificate in self:
            if certificate.move_id and certificate.move_id.state != 'cancel':
                raise UserError(self.env._("%s is already on an invoice.", certificate.name))
            if certificate.kind != 'progress' or certificate.reversal_of_id or certificate.net_amount <= 0:
                raise UserError(self.env._("%s goes on a document of its own.", certificate.name))
            policy = self.env['ncollection.construction.policy']._for(certificate.company_id, certificate.date)
            name = 'advance_received_account_id' if certificate.direction == 'owner' else 'advance_paid_account_id'
            if certificate.advance_amount and any(account != policy[name] for account, _part in certificate._from_held(
                    name, certificate.advance_amount, policy[name], certificate.advance_tax_ids)):
                raise UserError(self.env._("%s recovers an advance from an earlier account: invoice it alone.",
                                           certificate.name))

    def _create_invoice(self):
        """The document of one certificate, or of several that share it."""
        self = self.sorted('number')
        self.contract_id._construction_lock()
        if len(self) == 1 and self.move_id and self.move_id.state != 'cancel':
            return self.move_id
        if len(self) != 1:
            self._check_joint()
        for certificate in self:
            certificate._check_invoiceable()
        events = [self.env['ncollection.construction.posting']._claim(certificate, 'invoice') for certificate in self]
        contract, last = self.contract_id, self[-1]
        invoice_type, refund_type = MOVE_TYPES[contract.direction]
        origin_move, net = last.reversal_of_id.move_id, sum(self.mapped('net_amount'))
        # a reversal, or a correction worth less than nothing, is a credit note
        sign = -1 if last.reversal_of_id or last.currency_id.compare_amounts(net, 0.0) < 0 else 1
        lines = []
        for certificate in self:
            if len(self) > 1:
                lines.append({'display_type': 'line_section', 'name': certificate._period_label(),
                              'nc_certificate_id': certificate.id})
            for row in certificate._invoice_lines():
                if sign < 0 and not last.reversal_of_id:
                    row['price_unit'] = -row['price_unit']
                lines.append({**row, 'nc_certificate_id': certificate.id})
        journal = self.env['account.journal'].search([
            ('type', '=', 'sale' if contract.direction == 'owner' else 'purchase'),
            ('company_id', '=', contract.company_id.id)], limit=1)
        names = ', '.join(self.mapped('name'))
        move = self.env['account.move'].with_company(contract.company_id).create({
            'move_type': refund_type if sign < 0 else invoice_type, 'partner_id': contract.partner_id.id,
            'currency_id': contract.currency_id.id, 'journal_id': journal.id,
            'invoice_date': max(self.mapped('date')),
            'ref': '%s %s' % (contract.reference or contract.name, names), 'invoice_origin': names,
            'reversed_entry_id': origin_move.id or False,
            **({'invoice_currency_rate': origin_move.invoice_currency_rate} if origin_move else {}),
            'invoice_payment_term_id': contract.payment_term_id.id or False,
            **({'fiscal_position_id': contract.fiscal_position_id.id} if contract.fiscal_position_id else {}),
            'invoice_line_ids': [Command.create(line) for line in lines]})
        money = contract.currency_id
        if money.compare_amounts(move.amount_total, net * sign):
            if len(self) > 1:       # the tax of one invoice rounded as a whole: the signed amounts are not touched
                raise UserError(self.env._(
                    "One invoice would be %(invoice)s and the certificates add up to %(certificate)s, because the tax "
                    "is rounded over the whole invoice. Invoice them one by one.",
                    invoice=money.format(move.amount_total), certificate=money.format(net * sign)))
            raise UserError(self.env._(
                "The invoice would be %(invoice)s and the certificate says %(certificate)s. Check the taxes and the "
                "fiscal position.", invoice=money.format(move.amount_total), certificate=money.format(net * sign)))
        self.move_id = move
        for certificate, event in zip(self, events):
            event._sign(move)
            certificate.message_post(body=self.env._("Invoice prepared: %s", move._get_html_link()))
        return move

    def _period_label(self):
        """How the invoice names this certificate when it holds several."""
        start = format_date(self.env, self.date_from) if self.date_from else ''
        return '%s (%s)' % (self.name, ' - '.join(filter(None, [start, format_date(self.env, self.date)])))

    def _check_sources_posted(self):
        """An advance is recovered, and retention released, only from what the ledger already holds."""
        if self.reversal_of_id:
            return
        sources = self.browse()
        if self.kind == 'progress' and self.advance_amount:
            sources = self._live_advances()
        elif self.kind == 'retention':
            sources = self.contract_id.certificate_ids.filtered(
                lambda c: c.kind == 'progress' and c.state == 'approved' and c.retention_amount and not c.is_opening
                and not c._is_settled_without_invoice())
        waiting = sources.filtered(lambda c: c.move_id.state != 'posted')
        if waiting:
            raise UserError(self.env._("Post the invoice of %s first.", ', '.join(waiting.mapped('name'))))

    def _from_held(self, name, amount, current, taxes=None):
        """[(account, amount)]. A balance leaves the account it sits on, also after the policy named another one. An
        amount entered with its tax inside takes less off the account than it says."""
        details = self._tax_details([(amount, taxes)]) if taxes else False
        share = details['base_amount_currency'] / amount if details else 1.0
        accounts = self.env['ncollection.construction.policy'].sudo().search(
            [('company_id', '=', self.company_id.id), ('state', '=', 'approved')],
            order='effective_date').mapped(name)
        lines = self.contract_id.certificate_ids.move_id.filtered(lambda m: m.state != 'cancel').line_ids
        side, parts = 1 if name in ('retention_receivable_account_id', 'advance_paid_account_id') else -1, []
        for account in accounts - current:
            held = side * sum(lines.filtered(lambda x, a=account: x.account_id == a).mapped('amount_currency'))
            part = min(max(self.currency_id.round(held / share), 0.0), amount)
            if part:
                parts.append((account, part))
                amount = self.currency_id.round(amount - part)
        return parts + ([(current, amount)] if amount else [])

    def _own_invoice_lines(self):
        """The lines of the invoice that came from this certificate."""
        lines = self.move_id.invoice_line_ids
        return lines.filtered(lambda x: x.nc_certificate_id == self) if len(self.move_id.nc_certificate_ids) > 1 \
            else lines

    def _invoice_lines(self):
        """What the invoice says, line by line. Retention, advance and deductions carry no tax of their own unless the
        deduction reduces the taxable value."""
        self.ensure_one()
        if self.reversal_of_id:     # the same accounts, taxes and cost centres, whatever the policy says today
            return [{'name': x.name, 'quantity': x.quantity, 'price_unit': x.price_unit, 'account_id': x.account_id.id,
                     'tax_ids': [Command.set(x.tax_ids.ids)],
                     'analytic_distribution': x.analytic_distribution or False}
                    for x in self.reversal_of_id._own_invoice_lines() if x.display_type == 'product']
        owner = self.direction == 'owner'
        policy = self.env['ncollection.construction.policy']._for(self.company_id, self.date)
        analytic = {str(self.project_id.account_id.id): 100.0} if self.project_id.account_id else False
        plain = {'quantity': 1.0, 'tax_ids': [Command.clear()], 'analytic_distribution': False}
        retention_name = 'retention_receivable_account_id' if owner else 'retention_payable_account_id'
        advance_name = 'advance_received_account_id' if owner else 'advance_paid_account_id'
        retention, advance = policy[retention_name], policy[advance_name]
        taxes = [Command.set(self.tax_ids.ids)]
        if self.kind == 'advance':
            return [{**plain, 'name': self.env._("Advance payment, contract %s", self.contract_id.name),
                     'account_id': advance.id,
                     'price_unit': self.claim_amount, 'tax_ids': taxes}]
        if self.kind == 'retention':
            return [{**plain, 'name': self.env._("Retention released, contract %s", self.contract_id.name),
                     'account_id': account.id, 'price_unit': part, 'tax_ids': taxes}
                    for account, part in self._from_held(retention_name, self.claim_amount, retention)]
        if not owner:
            work = policy.subcontract_account_id
        elif policy.recognition_method == 'invoice':
            work = policy.revenue_account_id
        else:
            work = policy.contract_liability_account_id
        in_result = not owner or policy.recognition_method == 'invoice'
        rows = []
        for line in self.line_ids:
            # quantity x price only when that IS the certified amount; otherwise the invoice says the amount and names
            # the quantity, so a company that rounds tax over the whole invoice still bills exactly what was certified
            whole = not line.is_adjustment and abs(line.amount - line.quantity * line.unit_price) < 1e-7
            detail = line.note or ''
            if not whole and not line.is_adjustment:
                detail = ' '.join(filter(None, ['%g %s' % (line.quantity, line.uom_id.name), line.note]))
            progress = line._progress_text() if self.company_id.nc_construction_invoice_progress else ''
            rows.append({'name': '%s %s' % (line.item_id.code, line.item_id.name)
                         + (' - %s' % detail if detail else '') + ('\n%s' % progress if progress else ''),
                         'quantity': abs(line.quantity) if whole else 1.0,
                         'price_unit': (line.unit_price if line.quantity >= 0 else -line.unit_price) if whole
                         else line.amount,
                         'tax_ids': taxes, 'account_id': work.id,
                         'analytic_distribution': analytic if in_result else False})
        if self.retention_amount:
            rows.append({**plain, 'name': self.env._("Retention %s%%", self.retention_percent),
                         'account_id': retention.id,
                         'price_unit': -self.retention_amount})
        if self.advance_amount:
            rows += [{**plain, 'name': self.env._("Advance recovered"), 'account_id': account.id, 'price_unit': -part,
                      'tax_ids': [Command.set(self.advance_tax_ids.ids)]}
                     for account, part in self._from_held(
                         advance_name, self.advance_amount, advance, self.advance_tax_ids)]
        for deduction in self.deduction_ids:
            account = deduction.account_id or deduction._default_account(policy)
            rows.append({**plain, 'name': deduction.name, 'account_id': account.id, 'price_unit': -deduction.amount,
                         'tax_ids': taxes if deduction.reduces_tax else [Command.clear()],
                         'analytic_distribution': analytic})
        return rows

    def action_open_invoice(self):
        self.check_access('read')
        moves = self.sudo().move_id
        action = {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'name': self.env._('Invoice')}
        if len(moves) == 1:
            return {**action, 'view_mode': 'form', 'res_id': moves.id}
        return {**action, 'view_mode': 'list,form', 'domain': [('id', 'in', moves.ids)]}

    def _nc_print_kind_label(self):
        if self.direction == 'owner':
            return self.env._('Payment certificate')
        return self.env._('Subcontract certificate')


class ConstructionCertificateLine(models.Model):
    _name = 'ncollection.construction.certificate.line'
    _inherit = 'ncollection.construction.progress.line'
    _description = 'Certified item'
    _document_field = 'certificate_id'

    certificate_id = fields.Many2one('ncollection.construction.certificate', required=True, index=True,
                                     ondelete='cascade')
    contract_id = fields.Many2one(related='certificate_id.contract_id', store=True, index=True)
    project_id = fields.Many2one(related='certificate_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='certificate_id.company_id', store=True)
    currency_id = fields.Many2one(related='certificate_id.currency_id')
    direction = fields.Selection(related='certificate_id.direction', store=True)
    state = fields.Selection(related='certificate_id.state')
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item', required=True, index=True,
                              ondelete='restrict', domain="[('contract_id', '=', contract_id)]")
    uom_id = fields.Many2one(related='item_id.uom_id')
    contract_qty = fields.Float(string='Contract quantity', compute='_compute_progress', digits='Product Unit')
    available_qty = fields.Float(related='item_id.available_qty', string='To certify', digits='Product Unit')
    quantity = fields.Float(string='This period')
    previous_qty = fields.Float(string='Previous (approved)', readonly=True, digits='Product Unit', copy=False)
    before_qty = fields.Float(string='Previous', compute='_compute_progress', digits='Product Unit')
    before_percent = fields.Float(string='Previous %', compute='_compute_progress')
    cumulative_qty = fields.Float(string='Cumulative', compute='_compute_progress', digits='Product Unit')
    cumulative_percent = fields.Float(string='Cumulative %', compute='_compute_progress')
    remaining_qty = fields.Float(string='Remaining', compute='_compute_progress', digits='Product Unit')
    unit_price = fields.Float(readonly=True, digits='Product Price', groups='ncollection_construction.group_price')
    reversal_line_id = fields.Many2one('ncollection.construction.certificate.line', readonly=True, copy=False)
    is_adjustment = fields.Boolean(string='Adjustment', help="A difference in value on work already certified.")
    manual_amount = fields.Monetary(string='Adjustment value', groups='ncollection_construction.group_price')
    amount = fields.Monetary(compute='_compute_amount', store=True, groups='ncollection_construction.group_price')
    note = fields.Char()

    @api.depends('quantity', 'state', 'previous_qty', 'approved_qty', 'item_id')
    def _compute_progress(self):
        for line in self:
            # an approved certificate keeps the figures it was signed with, whatever a later variation changes
            line.contract_qty = line.approved_qty if line.state == 'approved' else line.item_id.planned_qty
            line.before_qty = line.previous_qty if line.state == 'approved' else line.item_id.certified_qty
            line.cumulative_qty = line.before_qty + (0.0 if line.is_adjustment else line.quantity)
            line.remaining_qty = line.contract_qty - line.cumulative_qty
            whole = line.contract_qty
            line.before_percent = 100.0 * line.before_qty / whole if whole else 0.0
            line.cumulative_percent = 100.0 * line.cumulative_qty / whole if whole else 0.0

    def _progress_text(self):
        """What the invoice line says beside the item: this period, the total to date, the item's last invoice."""
        self.ensure_one()
        if self.is_adjustment:
            return ''
        text = self.env._("This certificate: %(now)s%%. To date: %(total)s%%.", now='%.2f' % self.percent,
                          total='%.2f' % self.cumulative_percent)
        earlier = self.item_id.sudo().certificate_line_ids.certificate_id.filtered(
            lambda c: c.state == 'approved' and c.number < self.certificate_id.number and not c.reversal_of_id
            and not c.reversed_by_id and c.move_id.state == 'posted').sorted('number')[-1:]
        if earlier:
            text += ' ' + self.env._("Last invoiced on %s.", earlier.move_id.name)
        return text

    def _prices(self):
        """{line: the price in force on its certificate's date}. A reversal keeps the price of what it reverses, and
        work that is taken back goes at the price it was certified at. The BOQ is read once for all the lines of a
        certificate."""
        prices = {}
        for certificate, lines in self.sudo().grouped('certificate_id').items():
            if certificate.reversal_of_id:
                prices.update({line: line.unit_price for line in lines})
                continue
            rows = {row.item_id: row.unit_price for row in certificate.contract_id._boq_at(
                certificate.date).line_ids if row.item_id}
            for line in lines:
                prices[line] = rows[line.item_id] if line.item_id in rows else line.item_id.unit_price
                if line.quantity < 0 and not line.is_adjustment:
                    prices[line] = line.item_id._last_certified()[0]
        return prices

    @api.depends('quantity', 'unit_price', 'is_adjustment', 'manual_amount', 'item_id', 'certificate_id.date',
                 'previous_qty', 'reversal_line_id')
    def _compute_amount(self):
        """The value to date less the value before: cents lost on one certificate come back on the next, so the last
        one ends on the contract's own amount."""
        ready = self.sudo().filtered(lambda x: x.item_id and x.certificate_id.contract_id
                                     and x.certificate_id.state != 'approved')
        prices = ready._prices()
        for line in self.sudo():
            signed = line.certificate_id.state == 'approved'
            currency = line.currency_id or self.env.company.currency_id
            if line.is_adjustment:
                line.amount = line.manual_amount
            elif line.reversal_line_id:
                line.amount = -line.reversal_line_id.amount
            else:
                price = line.unit_price if signed else prices.get(line, 0.0)
                before = line.previous_qty if signed else line.item_id.certified_qty
                line.amount = currency.round(currency.round((before + line.quantity) * price)
                                             - currency.round(before * price))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line, price in lines.sudo().filtered(lambda x: not x.certificate_id.reversal_of_id)._prices().items():
            line.unit_price = price
        return lines

    @api.constrains('item_id', 'certificate_id', 'is_adjustment', 'quantity', 'manual_amount')
    def _check_line(self):
        for line in self:
            if line.item_id.contract_id != line.certificate_id.contract_id:
                raise ValidationError(self.env._("The work item belongs to another contract."))
            if line.is_adjustment and line.quantity:
                raise ValidationError(self.env._("An adjustment has a value and no quantity."))
            if line.is_adjustment and not (line.note or '').strip():
                raise ValidationError(self.env._("Write what the adjustment is for."))


class ConstructionCertificateDeduction(models.Model):
    _name = 'ncollection.construction.certificate.deduction'
    _inherit = 'ncollection.construction.line'
    _description = 'Certificate deduction'
    _document_field = 'certificate_id'

    certificate_id = fields.Many2one('ncollection.construction.certificate', required=True, index=True,
                                     ondelete='cascade')
    contract_id = fields.Many2one(related='certificate_id.contract_id', store=True)
    project_id = fields.Many2one(related='certificate_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='certificate_id.company_id', store=True)
    currency_id = fields.Many2one(related='certificate_id.currency_id')
    kind = fields.Selection(DEDUCTIONS, required=True, default='settlement')
    name = fields.Char(string='Reason', required=True)
    amount = fields.Monetary(required=True, groups='ncollection_construction.group_price')
    reduces_tax = fields.Boolean(string='Reduces the taxable value')
    account_id = fields.Many2one('account.account', groups='ncollection_construction.group_accountant',
                                 help="Empty: the account of the accounting policy.")
    material_line_id = fields.Many2one(
        'ncollection.construction.material.move.line', string='Material issued', ondelete='restrict',
        domain="[('project_id', '=', project_id), ('move_state', '=', 'approved')]")
    source_claimed = fields.Boolean(readonly=True, copy=False)

    _material_once = models.UniqueIndex('(material_line_id) WHERE source_claimed AND material_line_id IS NOT NULL',
                                        'This material was already deducted on another certificate.')

    @api.constrains('amount', 'certificate_id', 'material_line_id')
    def _check_amount(self):
        for line in self:
            if line.material_line_id and line.material_line_id.project_id != line.certificate_id.project_id:
                raise ValidationError(self.env._("%s belongs to another project.",
                                                 line.material_line_id.move_id.display_name))
            if line.amount < 0 and not line.certificate_id.reversal_of_id:
                raise ValidationError(self.env._("Amounts are entered as positive figures."))

    def _claim_sources(self):
        """Materials are deducted once, whichever certificate is approved first."""
        for line in self.filtered('material_line_id'):
            if line.material_line_id.subcontract_id and line.material_line_id.subcontract_id != line.contract_id:
                raise UserError(self.env._("That material was issued to another subcontractor."))
            if self.search_count([('material_line_id', '=', line.material_line_id.id), ('source_claimed', '=', True)],
                                 limit=1):
                raise UserError(self.env._("This material was already deducted on another certificate."))
            line.source_claimed = True

    def _default_account(self, policy):
        owner = self.certificate_id.direction == 'owner'
        name = 'deduction_expense_account_id' if owner else 'deduction_income_account_id'
        if self.kind == 'material' and not owner and policy.material_cost_account_id:
            name = 'material_cost_account_id'       # the material's cost goes back where it was charged
        if not policy[name]:
            raise UserError(self.env._("The accounting policy is missing: %s",
                                       policy._fields[name]._description_string(self.env)))
        return policy[name]


class ConstructionPosting(models.Model):
    """One row per accounting event. The database refuses the second one."""
    _name = 'ncollection.construction.posting'
    _description = 'Construction posting event'
    _order = 'id desc'

    company_id = fields.Many2one('res.company', required=True, readonly=True)
    project_id = fields.Many2one('project.project', readonly=True, index=True, ondelete='restrict')
    res_model = fields.Char(required=True, readonly=True)
    res_id = fields.Many2oneReference(model_field='res_model', required=True, readonly=True)
    purpose = fields.Char(required=True, readonly=True)
    move_id = fields.Many2one('account.move', readonly=True, index='btree_not_null', ondelete='restrict')
    active_event = fields.Boolean(default=True, readonly=True)
    signature = fields.Text(readonly=True, help="What the document says of its invoice, compared when it is posted.")

    _event_unique = models.UniqueIndex('(company_id, res_model, res_id, purpose) WHERE active_event',
                                       'This document was already posted.')

    def _sign(self, move):
        self.write({'move_id': move.id, 'signature': move._nc_construction_signature()})

    @api.model
    def _touch(self, records):
        """Two transactions that spend these rows must conflict. A lock alone does not make them, an UPDATE does."""
        for record in records.sorted('id'):
            self.env.cr.execute('UPDATE "%s" SET id = id WHERE id = %%s' % record._table, [record.id])
        self.env.invalidate_all(flush=True)

    @api.model
    def _claim(self, record, purpose):
        """Take the event, or say it is taken. An event whose entry was cancelled is retired, not deleted."""
        key = [('company_id', '=', record.company_id.id), ('res_model', '=', record._name), ('res_id', '=', record.id),
               ('purpose', '=', purpose), ('active_event', '=', True)]
        old = self.sudo().search(key)
        if old and (not old.move_id or old.move_id.state != 'cancel'):
            raise UserError(self.env._("%s was already posted.", record.display_name))
        old.active_event = False
        self.env.flush_all()
        return self.sudo().create({'company_id': record.company_id.id, 'res_model': record._name, 'res_id': record.id,
                                   'purpose': purpose, 'project_id': record.project_id.id
                                   if 'project_id' in record._fields else False})

    @api.model
    def _post_entry(self, record, purpose, journal, date, lines):
        """One posted journal entry for this event. The accounting lock dates are Odoo's and are not bypassed."""
        event = self._claim(record, purpose)
        move = self.env['account.move'].sudo().with_company(record.company_id).create({
            'move_type': 'entry', 'journal_id': journal.id, 'date': date, 'ref': record.display_name,
            'line_ids': lines})
        move._post(soft=False)
        event.move_id = move
        return move

    @api.model
    def _reverse_entry(self, record, purpose):
        """The linked opposite entry; the event is then free for a corrected document."""
        event = self.sudo().search([('company_id', '=', record.company_id.id), ('res_model', '=', record._name),
                                    ('res_id', '=', record.id), ('purpose', '=', purpose),
                                    ('active_event', '=', True)])
        move = event.move_id
        event.active_event = False          # first: an entry with a live event refuses every other reversal
        if move.state == 'posted':
            today = fields.Date.context_today(self)
            move._reverse_moves([{'date': max(move.date, today), 'ref': self.env._("Reversal of %s", move.name)}],
                                cancel=True)
        elif move:
            move.button_cancel()


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    nc_certificate_id = fields.Many2one('ncollection.construction.certificate', string='Payment certificate',
                                        readonly=True, copy=False, index='btree_not_null', ondelete='restrict',
                                        groups='ncollection_construction.group_reader')


class AccountMove(models.Model):
    _inherit = 'account.move'

    nc_certificate_ids = fields.One2many('ncollection.construction.certificate', 'move_id',
                                         string='Payment certificates',
                                         groups='ncollection_construction.group_reader')

    def _nc_construction_events(self):
        return self.env['ncollection.construction.posting'].sudo().search([
            ('move_id', 'in', self.ids), ('active_event', '=', True)]) if self.ids else self.env[
                'ncollection.construction.posting'].sudo()

    def _nc_construction_signature(self):
        """Everything the document decided about its invoice, in one comparable text."""
        self.ensure_one()
        rows, money = {}, self.currency_id

        def text(amount):       # the same whatever the reader's language
            return '%.*f' % (money.decimal_places, money.round(amount) or 0.0)
        for line in self.invoice_line_ids.filtered(lambda x: x.display_type == 'product'):
            key = json.dumps([line.account_id.id, sorted(line.tax_ids.ids),
                              sorted((line.analytic_distribution or {}).items())])
            rows[key] = rows.get(key, 0.0) + line.price_subtotal
        return json.dumps([self.move_type, self.partner_id.id, money.id, text(self.amount_total),
                           sorted((key, text(total)) for key, total in rows.items())])

    def _nc_foreign_credits(self):
        """{credit note: amount} that reduced this invoice without a certificate behind it. It is not a payment."""
        found = {}
        for line in self.line_ids.filtered(
                lambda x: x.account_id.account_type in ('asset_receivable', 'liability_payable')):
            for part in line.matched_debit_ids | line.matched_credit_ids:
                mine = 'debit' if part.debit_move_id == line else 'credit'
                other = (part.debit_move_id | part.credit_move_id) - line
                if other.move_id.move_type in ('out_refund', 'in_refund') \
                        and not other.move_id._nc_construction_events():
                    found[other.move_id] = found.get(other.move_id, 0.0) + part['%s_amount_currency' % mine]
        return found

    @api.constrains('state')
    def _check_construction_signature(self):
        """However it is posted. A check beside the engine, never an override of its posting (test_engine_boundary)."""
        for event in self.filtered(lambda m: m.state == 'posted')._nc_construction_events().filtered('signature'):
            if event.move_id._nc_construction_signature() != event.signature:
                raise UserError(self.env._(
                    "This invoice no longer says what %s says. Cancel it and create it again from the document.",
                    self.env[event.res_model].sudo().browse(event.res_id).display_name))
        if self.filtered(lambda m: m.state == 'posted')._nc_construction_retired():
            raise UserError(self.env._(
                "This entry was cancelled with its construction document. It is not posted again."))

    def _nc_construction_retired(self):
        """Events whose entry was cancelled or reversed: the entry stays as it is, whatever took its place."""
        return self.env['ncollection.construction.posting'].sudo().search([
            ('move_id', 'in', self.ids), ('active_event', '=', False)])

    def _nc_construction_guard(self, reverse=False):
        """An entry a construction document made is undone from that document, so both always tell the same story. The
        server's own cancellations run as superuser and pass; a reversal is asked from a constraint, which always runs
        as superuser, so the caller decides that one by what is recorded."""
        if (self.env.su and not reverse) or not self.ids:
            return
        # an entry already undone, and the entry that undid it, are closed history
        if self.reversed_entry_id._nc_construction_retired() or (
                self._nc_construction_retired() and not (reverse and self._nc_first_reversal())):
            raise UserError(self.env._("This entry was undone with its construction document, so it stays as it is."))
        for event in self._nc_construction_events():
            document = self.env[event.res_model].sudo().browse(event.res_id)
            if reverse or event.purpose != 'invoice':
                raise UserError(self.env._(
                    "This entry belongs to %s. Cancel or reverse that document instead.", document.display_name
                    if event.company_id in self.env.companies else self.env._("another company's document")))
            if event.move_id.state == 'posted':
                if document.reversed_by_id.move_id.filtered(lambda m: m.state != 'cancel'):
                    raise UserError(self.env._("%s was reversed, so its invoice stays.", document.display_name))
                document._check_undo()
        shared = self.env['ncollection.construction.allocation'].sudo().search(
            [('state', '=', 'approved'), ('source_line_id.move_id', 'in', self.ids)], limit=1)
        if shared:
            raise UserError(self.env._("The cost of this entry was shared by %s. Cancel that first.", shared.name))

    def _nc_first_reversal(self):
        """The reversal its own document is making now: the entry is posted and nothing else reverses it."""
        return all(move.state == 'posted' and len(move.reversal_move_ids) <= 1 for move in self)

    def write(self, vals):
        if vals.get('state') in ('draft', 'cancel'):        # also without the buttons
            self._nc_construction_guard()
        # the link between an undone entry and the entry that undid it is what keeps both closed: it is not cut
        if not self.env.su and (('reversed_entry_id' in vals and self.reversed_entry_id._nc_construction_retired())
                                or ('reversal_move_ids' in vals and self._nc_construction_retired())):
            raise UserError(self.env._("This entry was undone with its construction document, so it stays as it is."))
        return super().write(vals)

    def button_draft(self):
        self._nc_construction_guard()
        return super().button_draft()

    def button_cancel(self):
        self._nc_construction_guard()
        return super().button_cancel()

    @api.constrains('reversed_entry_id')
    def _check_construction_reversal(self):
        """Every reversal names the entry it reverses, so this holds for the wizard, a credit note and an import."""
        Posting = self.env['ncollection.construction.posting'].sudo()
        for move in self.filtered('reversed_entry_id'):
            origin = move.reversed_entry_id
            document = origin.sudo().nc_certificate_ids.reversed_by_id
            if document and Posting.search_count([     # the credit note of the certificate that reverses it
                    ('res_model', '=', document._name), ('res_id', 'in', document.ids), ('purpose', '=', 'invoice'),
                    ('active_event', '=', True), ('move_id', 'in', (False, move.id))], limit=1):
                continue
            origin._nc_construction_guard(reverse=True)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_construction(self):
        if self._nc_construction_events():
            raise UserError(self.env._(
                "This entry belongs to a construction document. Cancel it instead of deleting it."))
        if (self | self.reversed_entry_id)._nc_construction_retired():
            raise UserError(self.env._("This entry was undone with its construction document, so it stays as it is."))
