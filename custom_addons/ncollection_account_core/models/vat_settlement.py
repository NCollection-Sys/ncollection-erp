# -*- coding: utf-8 -*-
"""R10 (release twelve): automatic VAT net settlement - the net VAT position as REAL ledger balances.

Design (chosen by the owner: "per-posting net delta"):

* Opt-in per tax group (``account.tax.group``), using Odoo's OWN ``tax_payable_account_id`` /
  ``tax_receivable_account_id`` of that group, a settlement journal and a start date. Nothing happens for a group
  that is not switched on, and nothing dated before the start date is ever settled: history is never rewritten.
* When a document with VAT of such a group is POSTED (invoice, bill, credit note, refund, a cash-basis tax entry, a
  manual entry with tax lines), ONE settlement entry linked to it (``nc_vat_settlement_source_id``) moves its VAT
  out of
  the Input / Output VAT accounts (the tax repartition accounts of the group's taxes - never a cash-basis transition
  account, never a non-recoverable share, which has no tax account) into the group's VAT Payable or VAT Receivable,
  such that the two hold the group's NET position: payable when the business owes VAT, receivable when recoverable
  input VAT exceeds output VAT - never both at once (the entry moves the delta between them when the sign flips).
* The entry carries no tax, no tax grid / tag and no tax line: the tax return and every tax report keep reading the
  source documents, so nothing is declared twice; the Input / Output accounts keep their full movement history.
* Exactly once per document and group (a posted, non-reversed settlement is never repeated: retries, double clicks,
  re-runs, upgrades are no-ops), under a transaction-scoped advisory lock per tax group so concurrent postings compute
  the position one after another.
* Reopening the document (Edit / reset to draft) REVERSES its settlement (Odoo's own reversal, both entries stay for
  audit) and re-establishes the net split between payable and receivable; posting it again settles its new amounts.
* Every amount is in company currency (``balance``), so a foreign-currency document settles what was booked.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_is_zero

LOCK_NAMESPACE = 734210


class AccountTaxGroupSettlement(models.Model):
    _inherit = 'account.tax.group'

    nc_vat_auto_settle = fields.Boolean(
        string='Automatic VAT Settlement',
        help="On: every posted document with VAT of this group also posts one settlement entry that moves that VAT "
             "from the Input / Output VAT accounts to VAT Payable or VAT Receivable, which then hold the NET "
             "position. Tax reports keep reading the documents themselves.")
    nc_vat_settle_journal_id = fields.Many2one(
        'account.journal', string='Settlement Journal', check_company=True, domain="[('type', '=', 'general')]")
    nc_vat_settle_start = fields.Date(
        string='Settle From',
        help="Only documents dated on or after this date are settled; earlier balances stay where they are.")
    nc_vat_tax_account_ids = fields.Many2many('account.account', string='Input / Output VAT Accounts',
                                              compute='_compute_nc_vat_tax_accounts')

    def _compute_nc_vat_tax_accounts(self):
        for group in self:
            group.nc_vat_tax_account_ids = group._nc_vat_tax_accounts()

    def _nc_vat_tax_accounts(self):
        """The accounts the group's taxes book VAT on (their tax repartition lines), as configured: the Input VAT and
        Output VAT accounts. Never the payable / receivable themselves."""
        self.ensure_one()
        taxes = self.env['account.tax'].with_context(active_test=False).search([('tax_group_id', '=', self.id)])
        accounts = taxes.repartition_line_ids.filtered(lambda r: r.repartition_type == 'tax').account_id
        return accounts - self.tax_payable_account_id - self.tax_receivable_account_id

    @api.constrains('nc_vat_auto_settle', 'tax_payable_account_id', 'tax_receivable_account_id',
                    'nc_vat_settle_journal_id', 'nc_vat_settle_start')
    def _check_nc_vat_settlement(self):
        for group in self.filtered('nc_vat_auto_settle'):
            missing = [label for label, value in (
                (self.env._("VAT Payable Account"), group.tax_payable_account_id),
                (self.env._("VAT Receivable Account"), group.tax_receivable_account_id),
                (self.env._("Settlement Journal"), group.nc_vat_settle_journal_id),
                (self.env._("Settle From"), group.nc_vat_settle_start)) if not value]
            if missing:
                raise ValidationError(self.env._(
                    "Automatic VAT Settlement of %(group)s needs: %(missing)s.",
                    group=group.display_name, missing=', '.join(missing)))
            # the types Odoo's own charts use for the tax closing (UAE: 202003 liability_payable, 100103
            # asset_receivable - Odoo's closing entry posts there without a partner too) or a plain current account
            if group.tax_payable_account_id.account_type not in ('liability_current', 'liability_payable'):
                raise ValidationError(self.env._("The VAT Payable account must be a current liability."))
            if group.tax_receivable_account_id.account_type not in ('asset_current', 'asset_receivable'):
                raise ValidationError(self.env._("The VAT Receivable account must be a current asset."))

    def write(self, vals):
        if 'nc_vat_settle_start' in vals or 'tax_payable_account_id' in vals or 'tax_receivable_account_id' in vals:
            settled = self.env['account.move'].sudo().search_count(
                [('nc_vat_settlement_group_id', 'in', self.ids)], limit=1)
            if settled and any(group.nc_vat_auto_settle for group in self):
                raise UserError(self.env._(
                    "This tax group already has settlement entries: its accounts and start date cannot change. "
                    "Switch Automatic VAT Settlement off and on with a new start date instead."))
        return super().write(vals)

    # ------------------------------------------------------------------ the position
    def _nc_lock(self):
        """Serialise the position of this group. An advisory lock alone is not enough: Odoo runs REPEATABLE READ, so a
        transaction that waited would still read the position from its OLD snapshot. Touching the group's row makes a
        concurrent poster fail with a serialization error once the first commits - Odoo retries the request, and the
        retry reads the fresh position."""
        self.env.cr.execute('SELECT pg_advisory_xact_lock(%s, %s)', [LOCK_NAMESPACE, self.id])
        self.env.cr.execute('UPDATE account_tax_group SET write_date = write_date WHERE id = %s', [self.id])

    def _nc_position(self, company, date=None):
        """(payable balance, receivable balance) built by THIS group's settlement entries in ``company`` (company
        currency, debit positive) - AS OF ``date`` (entries dated on or before it) when given, else all of them.
        Manual entries on those accounts are not part of the automatic position."""
        self.ensure_one()
        self.env['account.move.line'].flush_model(['balance', 'account_id', 'move_id', 'parent_state', 'date'])
        self.env['account.move'].flush_model(['nc_vat_settlement_group_id', 'state'])
        self.env.cr.execute("""
            SELECT l.account_id, COALESCE(SUM(l.balance), 0)
              FROM account_move_line l JOIN account_move m ON m.id = l.move_id
             WHERE m.nc_vat_settlement_group_id = %s AND m.state = 'posted' AND l.company_id = %s
               AND l.account_id IN %s AND (%s::date IS NULL OR l.date <= %s::date)
             GROUP BY l.account_id""",
                            [self.id, company.id, (self.tax_payable_account_id.id, self.tax_receivable_account_id.id),
                             date, date])
        by_account = dict(self.env.cr.fetchall())
        if self.tax_payable_account_id == self.tax_receivable_account_id:
            return by_account.get(self.tax_payable_account_id.id, 0.0), 0.0
        return (by_account.get(self.tax_payable_account_id.id, 0.0),
                by_account.get(self.tax_receivable_account_id.id, 0.0))

    def _nc_split_from(self, payable, receivable, net_after):
        """Lines moving the payable / receivable from (``payable``, ``receivable``) to the split of ``net_after``:
        receivable = max(net, 0), payable = min(net, 0) - never a debit on the payable and a credit on the receivable
        at the same time."""
        if self.tax_payable_account_id == self.tax_receivable_account_id:
            return [(self.tax_payable_account_id, net_after - payable)]
        return [(self.tax_receivable_account_id, max(net_after, 0.0) - receivable),
                (self.tax_payable_account_id, min(net_after, 0.0) - payable)]

    def _nc_later_dates(self, company, date):
        """The dates AFTER ``date`` on which this group's settlement entries move the payable / receivable, with what
        they move each day: [(date, payable delta, receivable delta)] in date order. Between two of these dates the
        two accounts do not move (only settlement entries count in the automatic position)."""
        self.env['account.move.line'].flush_model(['balance', 'account_id', 'move_id', 'parent_state', 'date'])
        self.env['account.move'].flush_model(['nc_vat_settlement_group_id', 'state'])
        self.env.cr.execute("""
            SELECT l.date,
                   COALESCE(SUM(CASE WHEN l.account_id = %s THEN l.balance END), 0),
                   COALESCE(SUM(CASE WHEN l.account_id = %s AND l.account_id <> %s THEN l.balance END), 0)
              FROM account_move_line l JOIN account_move m ON m.id = l.move_id
             WHERE m.nc_vat_settlement_group_id = %s AND m.state = 'posted' AND l.company_id = %s
               AND l.account_id IN %s AND l.date > %s
             GROUP BY l.date ORDER BY l.date""",
                            [self.tax_payable_account_id.id, self.tax_receivable_account_id.id,
                             self.tax_payable_account_id.id, self.id, company.id,
                             (self.tax_payable_account_id.id, self.tax_receivable_account_id.id), date])
        return self.env.cr.fetchall()


class AccountMoveVatSettlement(models.Model):
    _inherit = 'account.move'

    nc_vat_settlement_source_id = fields.Many2one(
        'account.move', string='VAT Settled Document', index='btree_not_null', readonly=True, copy=False,
        help="The document whose VAT this entry settled (automatic VAT settlement).")
    nc_vat_settlement_group_id = fields.Many2one('account.tax.group', string='VAT Settlement Group', readonly=True,
                                                 copy=False, index='btree_not_null')
    nc_vat_settlement_reversed = fields.Boolean(readonly=True, copy=False)
    nc_vat_settlement_ids = fields.One2many('account.move', 'nc_vat_settlement_source_id',
                                            string='VAT Settlement Entries', readonly=True)
    nc_vat_settlement_count = fields.Integer(compute='_compute_nc_vat_settlement_count')

    def _compute_nc_vat_settlement_count(self):
        for move in self:
            move.nc_vat_settlement_count = len(move.nc_vat_settlement_ids)

    def action_nc_open_vat_settlements(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("VAT Settlement"), 'res_model': 'account.move',
                'view_mode': 'list,form', 'domain': [('id', 'in', self.nc_vat_settlement_ids.ids)]}

    # ------------------------------------------------------------------ hooks
    # NOT an override of ``_post`` / ``_reverse_moves``: those are engine computations the F1-T02 boundary guard
    # (tests/test_engine_boundary.py) forbids us to redefine. The settlement FOLLOWS a posting instead: Odoo's posting
    # ends with ``write({'state': 'posted'})`` on every move it posted (every path: action_post, auto-post cron,
    # payments, imports), and that write is where a settlement is added - after the document is final.
    def write(self, vals):
        result = super().write(vals)
        if vals.get('state') == 'posted':
            self.filtered(lambda m: m.state == 'posted' and not m.nc_vat_settlement_group_id)._nc_vat_settle()
        return result

    def _nc_vat_guard(self):
        """A settlement entry belongs to the engine: reopened, reversed or deleted by hand it would leave the VAT
        position out of step with the documents (Rule 4: mirrored at the ORM, not only by hiding buttons)."""
        if self.env.context.get('nc_vat_engine'):
            return
        if self.filtered('nc_vat_settlement_group_id'):
            raise UserError(self.env._(
                "This is an automatic VAT settlement entry. It follows its document: reopen (Edit) the document "
                "instead; the settlement is reversed and recalculated automatically."))

    def button_draft(self):
        self._nc_vat_guard()
        sources = self.filtered(lambda m: m.state == 'posted' and not m.nc_vat_settlement_group_id)
        sources._nc_vat_unsettle()
        return super().button_draft()

    def unlink(self):
        self._nc_vat_guard()
        return super().unlink()

    # ------------------------------------------------------------------ settlement
    def _nc_vat_settleable_lines(self):
        """{tax group: tax lines} of this posted document that automatic settlement applies to."""
        self.ensure_one()
        out, accounts = {}, {}
        for line in self.line_ids.filtered('tax_line_id'):
            group = line.tax_line_id.tax_group_id
            if not group.nc_vat_auto_settle or not group.nc_vat_settle_start or self.date < group.nc_vat_settle_start:
                continue
            if group not in accounts:
                accounts[group] = group._nc_vat_tax_accounts()          # once per group, not per tax line
            if line.account_id not in accounts[group]:
                continue                    # a transition (cash basis) account or anything that is not the VAT account
            out.setdefault(group, self.env['account.move.line'])
            out[group] |= line
        return out

    def _nc_vat_settle(self):
        Move = self.env['account.move'].sudo()
        for move in self:
            if move.state != 'posted':
                continue
            for group, lines in move._nc_vat_settleable_lines().items():
                group = group.sudo()
                group._nc_lock()
                existing = Move.search([('nc_vat_settlement_source_id', '=', move.id),
                                        ('nc_vat_settlement_group_id', '=', group.id),
                                        ('nc_vat_settlement_reversed', '=', False),
                                        ('reversed_entry_id', '=', False), ('state', '=', 'posted')], limit=1)
                if existing:
                    continue                # exactly once per document and group
                company = move.company_id
                rounding = company.currency_id.rounding
                by_account = {}
                for line in lines:
                    by_account[line.account_id] = by_account.get(line.account_id, 0.0) + line.balance
                net_doc = sum(by_account.values())
                if float_is_zero(net_doc, precision_rounding=rounding) and all(
                        float_is_zero(v, precision_rounding=rounding) for v in by_account.values()):
                    continue
                payable, receivable = group._nc_position(company, move.date)
                net_after = payable + receivable + net_doc
                amounts = [(account, -balance) for account, balance in by_account.items()]
                amounts += group._nc_split_from(payable, receivable, net_after)
                Move._nc_vat_create_entry(group, company, move.date, amounts, source=move,
                                          ref=self.env._("VAT settlement: %s", move.name))
                # a BACKDATED document changes the net of every later date too: keep the split right on each of them
                Move._nc_vat_rebalance_after(group, company, move.date)

    def _nc_vat_unsettle(self):
        """Reverse the settlement of documents being reopened, then restore the payable / receivable split - at the
        settlement's own date and at every later settlement date."""
        Move = self.env['account.move'].sudo()
        for move in self:
            active = Move.search([('nc_vat_settlement_source_id', '=', move.id),
                                  ('nc_vat_settlement_reversed', '=', False),
                                  ('reversed_entry_id', '=', False), ('state', '=', 'posted')])
            for settlement in active:
                group = settlement.nc_vat_settlement_group_id
                group._nc_lock()
                reversal = settlement._reverse_moves(default_values_list=[{
                    'date': settlement.date, 'ref': self.env._("Reversal of %s (document reopened)", settlement.name),
                    'nc_vat_settlement_source_id': move.id, 'nc_vat_settlement_group_id': group.id,
                }], cancel=False)
                reversal._post(soft=False)
                settlement.nc_vat_settlement_reversed = True
                Move._nc_vat_rebalance(group, settlement.company_id, settlement.date)
                Move._nc_vat_rebalance_after(group, settlement.company_id, settlement.date)

    @api.model
    def _nc_vat_rebalance(self, group, company, date):
        """After a reversal the payable / receivable may hold the net on the wrong side AS OF ``date``: one entry dated
        ``date`` puts it back."""
        payable, receivable = group._nc_position(company, date)
        amounts = group._nc_split_from(payable, receivable, payable + receivable)
        if all(float_is_zero(a, precision_rounding=company.currency_id.rounding) for _acc, a in amounts):
            return
        self._nc_vat_create_entry(group, company, date, amounts, source=None,
                                  ref=self.env._("VAT position: payable / receivable split"))

    @api.model
    def _nc_vat_rebalance_after(self, group, company, date):
        """Historical accuracy (R10 review): an entry dated ``date`` shifts the NET of every later date by the same
        amount, so on a later date the old split can now hold the net on the wrong side (a backdated bill turning a
        later payable day into a receivable one). Walk the later settlement dates in order with the running position
        and add, dated THAT day, only the split correction that day needs. Each correction is net zero (it only
        moves between payable and receivable), so no later net changes; between two settlement dates the accounts
        do not move, so the split is right on every date. Nothing is changed when no later date needs it (the usual
        case: a document posted today has no later dates)."""
        rounding = company.currency_id.rounding
        payable, receivable = group._nc_position(company, date)
        for day, day_payable, day_receivable in group._nc_later_dates(company, date):
            payable += day_payable
            receivable += day_receivable
            amounts = group._nc_split_from(payable, receivable, payable + receivable)
            if all(float_is_zero(a, precision_rounding=rounding) for _acc, a in amounts):
                continue
            self._nc_vat_create_entry(group, company, day, amounts, source=None,
                                      ref=self.env._("VAT position: payable / receivable split"))
            for account, amount in amounts:
                if account == group.tax_receivable_account_id and account != group.tax_payable_account_id:
                    receivable += amount
                else:
                    payable += amount

    @api.model
    def _nc_vat_create_entry(self, group, company, date, amounts, source, ref):
        rounding = company.currency_id.rounding
        line_vals = []
        for account, amount in amounts:
            amount = company.currency_id.round(amount)
            if float_is_zero(amount, precision_rounding=rounding):
                continue
            line_vals.append((0, 0, {
                'account_id': account.id, 'name': ref,
                'debit': amount if amount > 0 else 0.0, 'credit': -amount if amount < 0 else 0.0,
            }))
        if not line_vals:
            return self.browse()
        entry = self.sudo().with_company(company).create({
            'move_type': 'entry', 'journal_id': group.nc_vat_settle_journal_id.id, 'date': date, 'ref': ref,
            'company_id': company.id, 'line_ids': line_vals,
            'nc_vat_settlement_source_id': source.id if source else False,
            'nc_vat_settlement_group_id': group.id,
        })
        entry._post(soft=False)
        if source:
            source.message_post(body=self.env._("VAT settled by %(entry)s.", entry=entry._get_html_link()))
        return entry


class AccountTaxSettlement(models.Model):
    _inherit = 'account.tax'

    # R10: the settlement belongs to the TAX GROUP (one configuration for every tax of the group: input and output VAT
    # share it); shown and edited from the tax's Advanced Options so it is found where taxes are set up.
    nc_vat_auto_settle = fields.Boolean(related='tax_group_id.nc_vat_auto_settle', readonly=False)
    nc_vat_payable_account_id = fields.Many2one(related='tax_group_id.tax_payable_account_id', readonly=False,
                                                string='VAT Payable Account')
    nc_vat_receivable_account_id = fields.Many2one(related='tax_group_id.tax_receivable_account_id', readonly=False,
                                                   string='VAT Receivable Account')
    nc_vat_settle_journal_id = fields.Many2one(related='tax_group_id.nc_vat_settle_journal_id', readonly=False)
    nc_vat_settle_start = fields.Date(related='tax_group_id.nc_vat_settle_start', readonly=False)
    nc_vat_tax_account_ids = fields.Many2many(related='tax_group_id.nc_vat_tax_account_ids')


class AccountMoveReversalVatGuard(models.TransientModel):
    _inherit = 'account.move.reversal'

    def reverse_moves(self, is_modify=False):
        """Odoo's Reverse / Credit Note wizard: a settlement entry is reversed only by the engine (its document
        reopened), never by hand."""
        self.move_ids._nc_vat_guard()
        return super().reverse_moves(is_modify=is_modify)
