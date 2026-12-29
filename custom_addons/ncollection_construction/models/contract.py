# -*- coding: utf-8 -*-
"""A contract with an owner (we sell) or with a subcontractor (we buy). One model: the quantities, the certificates and
the balances obey the same rules; ``direction`` decides the party, the invoice type and the accounts.

The signed terms are a snapshot (``original_amount``, ``original_end``) taken when the contract is approved. What
changes them afterwards is an approved variation, which makes a new BOQ revision."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero

DIRECTIONS = [('owner', 'Owner contract'), ('subcontract', 'Subcontract')]
MOVE_TYPES = {'owner': ('out_invoice', 'out_refund'), 'subcontract': ('in_invoice', 'in_refund')}


class ConstructionContract(models.Model):
    _name = 'ncollection.construction.contract'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Construction contract'
    _order = 'date desc, id desc'
    _check_company_auto = True

    name = fields.Char(string='Number', copy=False, default='/', readonly=True)
    title = fields.Char(string='Subject', required=True)
    reference = fields.Char(string='Party reference')
    direction = fields.Selection(DIRECTIONS, required=True, default='owner', index=True)
    project_id = fields.Many2one('project.project', required=True, index=True, ondelete='restrict',
                                 domain=[('is_construction', '=', True)])
    company_id = fields.Many2one(related='project_id.company_id', store=True, index=True)
    partner_id = fields.Many2one('res.partner', string='Party', required=True, index=True, ondelete='restrict',
                                 check_company=True)
    currency_id = fields.Many2one('res.currency', required=True, default=lambda self: self.env.company.currency_id)
    owner_contract_id = fields.Many2one(
        'ncollection.construction.contract', string='Works for owner contract', check_company=True,
        ondelete='restrict',
        domain="[('project_id', '=', project_id), ('direction', '=', 'owner')]")
    origin_ref = fields.Reference(selection='_selection_origin', string='Origin',
                                  help="The opportunity or sales order the contract came from.")
    date = fields.Date(string='Signed on', required=True, default=fields.Date.context_today)
    date_start = fields.Date(string='Start')
    date_end = fields.Date(string='Contract end')
    original_end = fields.Date(readonly=True, copy=False)
    original_amount = fields.Monetary(readonly=True, copy=False, groups='ncollection_construction.group_price')
    extension_days = fields.Integer(string='Approved extension (days)', compute='_compute_variations',
                                    compute_sudo=True)
    variation_amount = fields.Monetary(string='Approved variations', compute='_compute_variations', compute_sudo=True,
                                       groups='ncollection_construction.group_price')
    revised_amount = fields.Monetary(string='Revised value', compute='_compute_variations', compute_sudo=True,
                                     groups='ncollection_construction.group_price')

    # ---- commercial terms
    retention_percent = fields.Float(string='Retention %')
    advance_amount = fields.Monetary(string='Agreed advance', groups='ncollection_construction.group_price')
    advance_recovery_percent = fields.Float(
        string='Advance recovery %', help="Share of each certificate kept to recover the advance, up to its balance.")
    tax_ids = fields.Many2many('account.tax', string='Taxes', check_company=True)
    payment_term_id = fields.Many2one('account.payment.term', check_company=True)
    fiscal_position_id = fields.Many2one('account.fiscal.position', check_company=True)
    certify_by = fields.Selection([('quantity', 'Quantity'), ('percent', 'Percentage')], default='quantity',
                                  required=True)
    analytic_account_id = fields.Many2one(related='project_id.account_id', string='Project cost centre')
    terms = fields.Html()

    item_ids = fields.One2many('ncollection.construction.boq.item', 'contract_id', string='Items')
    boq_ids = fields.One2many('ncollection.construction.boq', 'contract_id', string='BOQ revisions')
    boq_id = fields.Many2one('ncollection.construction.boq', string='BOQ in force', readonly=True, copy=False)
    certificate_ids = fields.One2many('ncollection.construction.certificate', 'contract_id')
    variation_ids = fields.One2many('ncollection.construction.variation', 'contract_id')
    guarantee_ids = fields.One2many('ncollection.construction.guarantee', 'contract_id',
                                    string='Guarantees and insurance')
    dispute_ids = fields.One2many('ncollection.construction.dispute', 'contract_id', string='Disputes')
    subcontract_ids = fields.One2many('ncollection.construction.contract', 'owner_contract_id', string='Subcontracts')

    certified_amount = fields.Monetary(compute='_compute_ledger', compute_sudo=True,
                                       groups='ncollection_construction.group_price')
    remaining_amount = fields.Monetary(string='Not certified yet', compute='_compute_ledger', compute_sudo=True,
                                       groups='ncollection_construction.group_price')
    invoiced_amount = fields.Monetary(compute='_compute_ledger', compute_sudo=True,
                                      groups='ncollection_construction.group_price')
    paid_amount = fields.Monetary(compute='_compute_ledger', compute_sudo=True,
                                  groups='ncollection_construction.group_price')
    due_amount = fields.Monetary(string='Open balance', compute='_compute_ledger', compute_sudo=True,
                                 groups='ncollection_construction.group_price')
    retention_balance = fields.Monetary(string='Retention held', compute='_compute_ledger', compute_sudo=True,
                                        groups='ncollection_construction.group_price')
    advance_balance = fields.Monetary(string='Advance to recover', compute='_compute_ledger', compute_sudo=True,
                                      groups='ncollection_construction.group_price')
    certified_percent = fields.Float(string='Certified %', compute='_compute_ledger', compute_sudo=True)

    # completed: the work is done (final account), its money is still being settled. closed: every balance is zero.
    state = fields.Selection(selection_add=[('completed', 'Completed'), ('closed', 'Closed')],
                             ondelete={'completed': 'set default', 'closed': 'set default'})
    completed_on = fields.Date(readonly=True, copy=False)
    advance_ids = fields.One2many('ncollection.construction.certificate', 'contract_id', string='Advances',
                                  domain=[('kind', '=', 'advance'), ('state', '!=', 'cancelled')])
    release_ids = fields.One2many('ncollection.construction.certificate', 'contract_id', string='Retention releases',
                                  domain=[('kind', '=', 'retention'), ('state', '!=', 'cancelled')])
    only_user_ids = fields.Many2many(
        'res.users', 'nc_construction_contract_user_rel', 'contract_id', 'user_id', string='Only these users',
        help="Empty: the whole project team. Otherwise only the people named here, the project manager and whoever "
             "holds All projects see this contract and its documents.")

    _name_unique = models.UniqueIndex("(company_id, name) WHERE name <> '/'", 'This contract number is already used.')
    _retention_range = models.Constraint('CHECK(retention_percent >= 0 AND retention_percent <= 100)',
                                         'Retention is between 0 and 100%.')
    _recovery_range = models.Constraint('CHECK(advance_recovery_percent >= 0 AND advance_recovery_percent <= 100)',
                                        'Advance recovery is between 0 and 100%.')

    _nc_report = 'ncollection_construction.report_contract'

    @api.model
    def _selection_origin(self):
        return [(name, self.env[name]._description) for name in ('crm.lead', 'sale.order') if name in self.env]

    # ---- the web portal: named people only, nobody by default
    portal_partner_ids = fields.Many2many(
        'res.partner', 'nc_construction_contract_portal_rel', 'contract_id', 'partner_id', string='Portal users',
        domain=[('user_ids', '!=', False)],
        help="These people see this contract, its measurements, certificates and variations on the web portal.")
    portal_prices = fields.Boolean(string='Show amounts', default=True,
                                   help="Off: the portal shows quantities and percentages only.")
    portal_requests = fields.Boolean(string='May send measurements and variation requests', default=True)

    def _is_live(self):
        return self.state in ('approved', 'completed', 'closed')

    @api.depends('variation_ids.state', 'variation_ids.amount_delta', 'boq_id', 'state', 'original_amount',
                 'boq_ids.amount_total', 'certificate_ids.price_gap')
    def _compute_variations(self):
        for contract in self:
            approved = contract.sudo().variation_ids.filtered(lambda v: v.state == 'approved')
            contract.variation_amount = sum(approved.mapped('amount_delta'))
            contract.extension_days = sum(approved.mapped('extension_days'))
            # not the BOQ total: a new price is worth something only on the work that was still to certify
            contract.revised_amount = contract._value_at() if contract._is_live() \
                else contract.boq_ids[:1].amount_total

    def _value_at(self, date=None):
        """The approved value, with the variations in effect on ``date`` (all of them without one). Work certified at
        the price of its own date, when the contract already had another, counts at what it was certified for."""
        this = self.sudo()
        variations = this.variation_ids.filtered(
            lambda v: v.state == 'approved' and (not date or v.effective_date <= date))
        certificates, gap = this.certificate_ids.filtered(
            lambda c: c.state == 'approved' and (not date or c.date <= date)), 0.0
        for certificate in certificates:
            priced = certificate.priced_boq_id.effective_date
            gap += certificate._price_gap_at(this._boq_at(date)) if date and priced and priced > date \
                else certificate.price_gap
        return this.original_amount + sum(variations.mapped('amount_delta')) + gap

    def _net_of_tax(self, amount):
        """Prices that include a tax hold money that is neither revenue nor cost."""
        taxes = self.sudo().tax_ids
        if not amount or not any(taxes.mapped('price_include')):
            return amount
        return taxes.compute_all(amount, self.currency_id, 1.0, partner=self.partner_id)['total_excluded']

    @api.depends('certificate_ids.state', 'certificate_ids.move_id.payment_state')
    def _compute_ledger(self):
        for contract in self:
            certificates = contract.sudo().certificate_ids.filtered(lambda c: c.state == 'approved')
            contract.certified_amount = sum(certificates.mapped('gross_amount'))
            contract.remaining_amount = contract.revised_amount - contract.certified_amount
            contract.certified_percent = 100.0 * contract.certified_amount / contract.revised_amount \
                if contract.revised_amount else 0.0
            contract.retention_balance = sum(certificates.mapped('retention_amount')) \
                + sum(certificates.mapped('opening_retention')) \
                - sum(certificates.filtered(lambda c: c.kind == 'retention').mapped('claim_amount'))
            contract.advance_balance = sum(
                certificates.filtered(lambda c: c.kind == 'advance').mapped('claim_amount')) \
                + sum(certificates.mapped('opening_advance')) \
                - sum(certificates.mapped('advance_amount'))
            total = residual = credited = 0.0
            for move in certificates.move_id.filtered(lambda m: m.state == 'posted'):
                sign = -1 if move.move_type.endswith('refund') else 1
                total += sign * move.currency_id._convert(
                    move.amount_total, contract.currency_id, contract.company_id, move.date)
                residual += sign * move.currency_id._convert(
                    move.amount_residual, contract.currency_id, contract.company_id, move.date)
                credited += sign * move.currency_id._convert(
                    sum(move._nc_foreign_credits().values()), contract.currency_id, contract.company_id, move.date)
            contract.invoiced_amount, contract.due_amount = total, residual
            contract.paid_amount = total - residual - credited

    def _require_open(self, completed=False):
        """New work needs a contract in force. ``completed``: what is asked is allowed after its completion too."""
        self.ensure_one()
        if self.state == 'completed' and not completed:
            raise UserError(self.env._("The work of %s is complete. Reopen the contract first.", self.name))
        if self.state not in ('approved', 'completed'):
            raise UserError(self.env._("The contract is not in force."))

    def _advance_claimed(self):
        """How much of the agreed advance was already claimed."""
        self.ensure_one()
        approved = self.certificate_ids.filtered(lambda c: c.state == 'approved')
        if any(approved.mapped('opening_advance')):
            return self.advance_amount          # only what is left of it was brought in: it was all paid
        return sum(approved.filtered(lambda c: c.kind == 'advance').mapped('claim_amount'))

    def _advance_ledger(self):
        """Which certificate recovered which advance: [{advance, certificate, amount, left}], the oldest advance first.
        Worked out from the approved certificates each time, so it always adds up to the balance."""
        rows = []
        for contract in self.sudo():
            approved = contract.certificate_ids.filtered(lambda c: c.state == 'approved').sorted('number')
            money = contract.currency_id
            left = [[c, c.opening_advance] for c in approved if c.opening_advance] + [
                [c, c.claim_amount] for c in approved.filtered(
                    lambda c: c.kind == 'advance' and not c.reversal_of_id and not c.reversed_by_id).sorted(
                        lambda c: (c.date, c.number))]
            for certificate in approved.filtered(lambda c: c.kind == 'progress' and c.advance_amount
                                                 and not c.reversal_of_id and not c.reversed_by_id):
                amount = certificate.advance_amount
                for source in left:
                    part = min(source[1], amount)
                    if money.compare_amounts(part, 0.0) > 0:
                        source[1] = money.round(source[1] - part)
                        amount = money.round(amount - part)
                        rows.append({'advance': source[0], 'certificate': certificate, 'amount': part,
                                     'left': source[1]})
        return rows

    # ------------------------------------------------------------------ rules
    @api.constrains('project_id', 'owner_contract_id', 'direction', 'partner_id', 'currency_id')
    def _check_relations(self):
        for contract in self:
            if not contract.project_id.is_construction:
                raise ValidationError(self.env._("Choose a construction project."))
            owner = contract.owner_contract_id
            if owner and (owner.direction != 'owner' or owner.project_id != contract.project_id):
                raise ValidationError(self.env._("The owner contract must belong to the same project."))
            if owner and contract.direction == 'owner':
                raise ValidationError(self.env._("Only a subcontract works for an owner contract."))
            if contract.direction == 'owner' and contract.project_id.partner_id \
                    and contract.partner_id.commercial_partner_id \
                    != contract.project_id.partner_id.commercial_partner_id:
                raise ValidationError(self.env._("The contract party is not the project's customer."))

    @api.constrains('date_start', 'date_end')
    def _check_dates(self):
        for contract in self:
            if contract.date_start and contract.date_end and contract.date_end < contract.date_start:
                raise ValidationError(self.env._("The contract ends before it starts."))

    # who sees the contract may change while it is in force; its terms may not
    _access_fields = frozenset({'only_user_ids', 'portal_partner_ids', 'portal_prices', 'portal_requests'})
    _workflow_open_fields = _access_fields

    @api.model_create_multi
    def create(self, vals_list):
        if any(vals.get('only_user_ids') or vals.get('portal_partner_ids') for vals in vals_list):
            self._require_group('project_manager')
        contracts = super().create(vals_list)
        for contract in contracts.filtered(lambda c: c.name in (False, '/')):
            contract.sudo().name = self.env['ir.sequence'].with_company(contract.company_id).next_by_code(
                'ncollection.construction.contract.%s' % contract.direction) or '/'
        return contracts

    def write(self, vals):
        if self._access_fields & set(vals):
            self._require_group('project_manager')
        fixed = {'project_id', 'direction', 'currency_id'} & set(vals)
        if fixed and any(c.sudo().boq_ids or c.sudo().certificate_ids for c in self):
            for name in ('project_id', 'direction', 'currency_id'):
                if name in vals and any((c[name].id if name != 'direction' else c[name]) != vals[name] for c in self):
                    raise UserError(self.env._("A contract with a BOQ keeps its project, direction and currency."))
        return super().write(vals)

    def _approval_contract(self):
        return self

    def _approval_amount(self):
        boq = self.sudo().boq_ids.filtered(lambda b: b.state in ('draft', 'submitted', 'approved'))[:1]
        return self.currency_id._convert(boq.amount_total, self.company_id.currency_id, self.company_id, self.date)

    def _check_ready(self):
        self.ensure_one()
        boq = self.sudo().boq_ids.filtered(lambda b: b.revision == 0)
        if not boq or not boq.line_ids.filtered(lambda x: x.kind == 'item'):
            raise UserError(self.env._("Add the bill of quantities before sending the contract for review."))
        boq._check_lines()

    def _before_approved(self):
        boq = self.boq_ids.filtered(lambda b: b.revision == 0)
        boq.ensure_one()
        boq._put_in_force(self.date_start or self.date)

    def _after_approved(self):
        self.write({'original_amount': self.boq_id.amount_total, 'original_end': self.date_end})

    def _before_cancel(self):
        if self.certificate_ids.filtered(lambda c: c.state == 'approved') or self.env[
                'ncollection.construction.measurement'].search_count(
                    [('state', '=', 'approved'), '|', ('contract_id', '=', self.id), ('subcontract_id', '=', self.id)],
                    limit=1):
            raise UserError(self.env._("Work was already accepted or certified on this contract. Close it instead."))

    def _open_points(self):
        """What is still pending before the final settlement, in words."""
        self.ensure_one()
        contract, points = self.sudo(), []
        money = contract.currency_id
        for dispute in contract.dispute_ids.filtered(lambda d: d.state == 'open'):
            points.append(self.env._("Dispute not settled: %s", dispute.name))
        for doc in contract.certificate_ids.filtered(lambda c: c.state in ('draft', 'submitted', 'rejected')):
            points.append(self.env._("Certificate %s is not final", doc.name))
        for doc in contract.certificate_ids.filtered(
                lambda c: c.state == 'approved' and not c.is_opening and c.move_id.state != 'posted'
                and not c._is_settled_without_invoice()):
            points.append(self.env._("Certificate %s has no posted invoice", doc.name))
        for move in contract.certificate_ids.move_id.filtered(lambda m: m.state == 'posted'):
            for credit in move._nc_foreign_credits():
                points.append(self.env._("Credit note %(credit)s reduced %(invoice)s without a certificate",
                                         credit=credit.name, invoice=move.name))
        for doc in contract.variation_ids.filtered(lambda v: v.state in ('draft', 'submitted')):
            points.append(self.env._("Variation %s is not decided", doc.name))
        for balance, label in ((contract.retention_balance, self.env._("Retention not released: %s")),
                               (contract.advance_balance, self.env._("Advance not recovered: %s")),
                               (contract.due_amount, self.env._("Unpaid balance: %s"))):
            if not money.is_zero(balance):
                points.append(label % money.format(balance))
        return points

    def _work_left(self, certificate=None, asked=None):
        """Work that a completed contract would leave behind, in words. ``asked``: what ``certificate`` takes now."""
        self.ensure_one()
        contract, points = self.sudo(), []
        open_states = ('draft', 'submitted', 'rejected')
        for doc in self.env['ncollection.construction.measurement'].sudo().search([
                ('state', 'in', open_states), '|', ('contract_id', '=', contract.id),
                ('subcontract_id', '=', contract.id)]):
            points.append(self.env._("Measurement %s is not final", doc.name))
        mine = certificate or contract.certificate_ids.browse()
        for doc in contract.certificate_ids.filtered(
                lambda c: c.kind == 'progress' and c.state in open_states) - mine:
            points.append(self.env._("Certificate %s is not final", doc.name))
        for doc in contract.variation_ids.filtered(lambda v: v.state in open_states):
            points.append(self.env._("Variation %s is not decided", doc.name))
        for item in contract.item_ids:
            left = item.available_qty - (asked or {}).get(item, 0.0)
            if qty_gt(item.uom_id, left, 0.0):
                points.append(self.env._("%(item)s: %(left)g accepted and not certified", item=item.display_name,
                                         left=left))
        return points

    def _complete(self, reason):
        for contract in self:
            contract.write({'state': 'completed', 'completed_on': fields.Date.context_today(self)})
            contract.message_post(body=reason)

    def _reopen(self, reason):
        for contract in self:
            contract.write({'state': 'approved', 'completed_on': False})
            contract.message_post(body=reason)

    def action_complete(self):
        """The work is done: no more measurements, variations or progress certificates. The money goes on."""
        self._require_group('manager')
        self.check_access('read')
        for contract in self:
            contract.sudo()._construction_lock()
            if contract.state != 'approved':
                raise UserError(self.env._("Only a contract in force can be completed."))
            points = contract._work_left()
            if points:
                raise UserError(self.env._("Work is left on this contract:\n%s", '\n'.join(points)))
            contract.sudo()._complete(self.env._("Work completed."))

    def action_reopen(self):
        self._require_group('manager')
        self.check_access('read')
        for contract in self:
            contract.sudo()._construction_lock()
            if contract.state != 'completed':
                raise UserError(self.env._("Only a completed contract can be reopened."))
            contract.sudo()._reopen(self.env._("Contract reopened."))

    def action_close(self):
        self._require_group('manager', 'accountant')
        self.check_access('read')
        for contract in self:
            contract.sudo()._construction_lock()
            if contract.state not in ('approved', 'completed'):
                raise UserError(self.env._("Only an approved contract can be closed."))
            points = contract._open_points()
            if points:
                raise UserError(self.env._("Settle these before closing:\n%s", '\n'.join(points)))
            contract.sudo().state = 'closed'
            contract.sudo().message_post(body=self.env._("Final settlement: every balance is zero."))

    def action_open_points(self):
        self._require_group('price')
        self.check_access('read')
        points = self._open_points()
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'title': self.env._("Before closing"), 'sticky': bool(points), 'type': 'warning' if points else 'success',
            'message': '; '.join(points) or self.env._("Nothing is pending.")}}

    # ------------------------------------------------------------------ BOQ
    def _boq_at(self, date):
        """The BOQ in force on ``date``: its prices are the ones a certificate of that date uses."""
        self.ensure_one()
        return self.sudo().boq_ids.filtered(
            lambda b: b.state == 'approved' and b.effective_date and b.effective_date <= date
        ).sorted(lambda b: (b.effective_date, b.revision))[-1:] or self.sudo().boq_ids.filtered(
            lambda b: b.state == 'approved').sorted('revision')[:1]

    def action_open_boq(self):
        self.ensure_one()
        boq = self.boq_id or self.boq_ids[:1]
        if not boq:
            boq = self.env['ncollection.construction.boq'].create({'contract_id': self.id, 'name': self.title})
        return {'type': 'ir.actions.act_window', 'res_model': boq._name, 'res_id': boq.id, 'view_mode': 'form'}

    def _open(self, model, name, domain, context=None):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': name, 'view_mode': 'list,form', 'domain': domain,
                'res_model': 'ncollection.construction.%s' % model, 'context': {
                    'default_project_id': self.project_id.id, 'default_contract_id': self.id, **(context or {})}}

    def _new(self, model, name, context=None):
        """A new document of this contract, its form open."""
        return {**self._open(model, name, []), 'view_mode': 'form', 'views': [(False, 'form')], 'domain': False,
                'context': {'default_contract_id': self.id, **(context or {})}}

    def action_new_measurement(self):
        return self._new('measurement', self.env._('Site measurement'))

    def action_new_certificate(self):
        return self._new('certificate', self.env._('Payment certificate'))

    def action_new_variation(self):
        return self._new('variation', self.env._('Variation order'))

    def action_claim_advance(self):
        return self._new('certificate', self.env._('Advance payment'), {'default_kind': 'advance'})

    def action_release_retention(self):
        return self._new('certificate', self.env._('Retention release'), {'default_kind': 'retention'})

    def action_open_measurements(self):
        action = self._open('measurement', self.env._('Site measurements'), [
            '|', ('contract_id', '=', self.id), ('subcontract_id', '=', self.id)])
        return {**action, 'context': {'default_contract_id': self.id}}

    def action_open_certificates(self):
        return self._open('certificate', self.env._('Certificates'), [('contract_id', '=', self.id)])

    def action_open_items(self):
        return self._open('boq.item', self.env._('Item balances'), [('contract_id', '=', self.id)])

    def action_open_subcontracts(self):
        return self._open('contract', self.env._('Subcontracts'), [('owner_contract_id', '=', self.id)], {
            'default_direction': 'subcontract', 'default_owner_contract_id': self.id})

    def action_open_variations(self):
        return self._open('variation', self.env._('Variations'), [('contract_id', '=', self.id)])

    def _nc_print_kind_label(self):
        return self.env._('Subcontract') if self.direction == 'subcontract' else self.env._('Contract')


class ConstructionDispute(models.Model):
    _name = 'ncollection.construction.dispute'
    _inherit = ['mail.thread', 'ncollection.construction.guard']
    _description = 'Contract dispute'
    _order = 'date desc, id desc'

    name = fields.Char(string='Subject', required=True)
    contract_id = fields.Many2one('ncollection.construction.contract', required=True, index=True, ondelete='restrict')
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    currency_id = fields.Many2one(related='contract_id.currency_id')
    certificate_id = fields.Many2one('ncollection.construction.certificate',
                                     domain="[('contract_id', '=', contract_id)]")
    date = fields.Date(default=fields.Date.context_today, required=True)
    amount = fields.Monetary(string='Disputed amount', groups='ncollection_construction.group_price')
    description = fields.Text()
    resolution = fields.Text()
    state = fields.Selection([('open', 'Open'), ('settled', 'Settled')], default='open', required=True, readonly=True,
                             tracking=True, copy=False)

    def write(self, vals):
        if 'state' in vals and not self.env.su:
            raise UserError(self.env._("The status changes only through its own buttons."))
        return super().write(vals)

    def action_settle(self):
        self.check_access('write')
        for dispute in self:
            if not (dispute.resolution or '').strip():
                raise UserError(self.env._("Write how the dispute was settled first."))
            dispute.sudo().state = 'settled'


def qty_gt(line_uom, a, b):
    """a > b at the unit's own rounding."""
    return float_compare(a, b, precision_rounding=line_uom.rounding or 0.01) > 0


def qty_zero(line_uom, a):
    return float_is_zero(a, precision_rounding=line_uom.rounding or 0.01)
