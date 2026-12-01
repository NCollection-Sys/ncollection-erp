# -*- coding: utf-8 -*-
"""Requirement 14: Undo of a POSTED accounting document = an accounting-aware compensating reversal.

Undo never rewrites a posted entry (audit_undo.py keeps refusing that). What it can do for a posted document is what
an accountant would do, with Odoo's own engine, AS THE USER:

* the event that put the document in the books - its creation, or its posting (state -> posted) - is undone by
  REVERSING the document:
    - invoice / bill / credit note / receipt / journal entry: Odoo's reversal (``_reverse_moves``): a credit note,
      vendor credit note or reversing entry dated TODAY (a locked period is never written into), same taxes, accounts,
      partner and currency (multi-currency at the original rate, as Odoo reverses). Unpaid: the reversal is matched to
      the original, which then shows Reversed. Paid or partly paid: the reversal is posted but NOT matched - the
      payments stay where they are and the partner keeps a credit to apply or refund (shown before confirming);
    - payment / receipt / internal-transfer payment: the reversal of its journal entry (Odoo's "Reverse Entry"), only
      while the payment is matched to nothing (invoice, bill or bank line): otherwise Unreconcile first - Undo never
      breaks a reconciliation;
* a later FIELD change of a posted document is NOT undone by reversing the whole document: the preview refuses it,
  explains why and names the alternatives (Reset to Draft where Odoo allows it, a credit note, the Undo of the
  posting event).

Preview first (strategy, documents created, amounts, linked payments / reconciliations), explicit confirmation, the
preview's fingerprint must still match, one Undo per event (``unique(original_log_ref)``), locks taken NOWAIT, the
whole operation in one transaction. The original event is never edited; the reversal writes its own audit events,
linked to this Undo (undo_scope), and the ledger row records the resulting document.
"""
import json
import logging

import psycopg2

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, mute_logger

from .audit_flags import undo_scope

_logger = logging.getLogger(__name__)

POSTED_MOVE = 'posted'
POSTED_PAYMENT = ('in_process', 'paid')


class AuditUndoReversal(models.Model):
    _inherit = 'ncollection.audit.undo'

    kind = fields.Selection(selection_add=[('reverse', 'Reverse posted document')],
                            ondelete={'reverse': 'cascade'})
    mode = fields.Selection(selection_add=[('reverse', 'Reversed by a compensating entry')],
                            ondelete={'reverse': 'set null'})

    # ------------------------------------------------------------------ which events qualify
    @api.model
    def _nc_posting_event(self, log, record):
        """True when this event is the one that put ``record`` in the books: its creation, or a change of its state
        to posted. Any other change of a posted document is a FIELD change and is never undone by reversing it."""
        if log.nc_action == 'create':
            return True
        if log.nc_action != 'update':
            return False
        targets = POSTED_PAYMENT if record._name == 'account.payment' else (POSTED_MOVE,)
        for line in log.line_ids:
            if line.field_name == 'state' and (line.new_value or '').strip("'\" ") in targets:
                return True
        return False

    @api.model
    def _nc_reversal_target(self, log):
        model, record = self._nc_target(log)
        if model is None or model._name not in ('account.move', 'account.payment') or not record.sudo().exists():
            return None
        sudo = record.sudo()
        if model._name == 'account.move' and sudo.state == POSTED_MOVE:
            return record
        if model._name == 'account.payment' and sudo.state in POSTED_PAYMENT and sudo.move_id.state == POSTED_MOVE:
            return record
        return None

    # ------------------------------------------------------------------ preview
    @api.model
    def _nc_analyse(self, log, selected=None):
        result = super()._nc_analyse(log, selected)
        if result.get('available') or log.nc_action not in ('create', 'update'):
            return result
        record = self._nc_reversal_target(log)
        if record is None or not self.env.user.has_group('ncollection_audit.group_audit_undo'):
            return result
        if self.sudo().search_count([('original_log_ref', '=', log.id), ('kind', '!=', 'version')]):
            return result                                       # already undone: keep that refusal
        if not self._nc_posting_event(log, record):
            return self._nc_refuse(
                self.env._("This change was made to a document that is now posted. Undo does not rewrite a posted "
                           "document, and reversing the whole document would undo more than this change."),
                self.env._("To correct it: Reset to Draft from the document (when the period and the document allow "
                           "it), or issue a Credit Note / reversing entry. To cancel the whole document, Undo the "
                           "event that created or posted it."))
        if not record.has_access('write'):
            return self._nc_refuse(self.env._("You are not allowed to change this document."))
        return self._nc_reversal_plan(log, record)

    @api.model
    def _nc_reversal_plan(self, log, record):
        env = self.env
        today = fields.Date.context_today(self)
        move = record.sudo() if record._name == 'account.move' else record.sudo().move_id
        lock = move._get_violated_lock_dates(today, bool(move.line_ids.tax_ids)) if hasattr(
            move, '_get_violated_lock_dates') else []
        if lock:
            return self._nc_refuse(env._("Today's date is in a locked period, so no reversal can be posted."),
                                   env._("Ask an accounting manager about the lock dates."))
        related, rows = [], []
        currency = move.currency_id
        amount = abs(move.amount_total_signed) if move.is_invoice(include_receipts=True) else sum(
            move.line_ids.mapped('debit'))
        shown = abs(move.amount_total) if move.is_invoice(include_receipts=True) else amount
        rows.append({'field': 'amount', 'label': env._("Amount"), 'current': currency.format(shown),
                     'restore': env._("reversed"), 'restorable': False, 'conflict': False})
        if record._name == 'account.payment':
            matched = record.sudo().move_id.line_ids.filtered(
                lambda line: line.account_id.reconcile and (line.matched_debit_ids or line.matched_credit_ids))
            if matched:
                partners = (matched.matched_debit_ids.debit_move_id |
                            matched.matched_credit_ids.credit_move_id).move_id
                return self._nc_refuse(
                    env._("This payment is matched to %(docs)s. Undo never breaks a reconciliation.",
                          docs=', '.join(partners.mapped('display_name'))[:400]),
                    env._("Unreconcile it first (Accounting, or Bank Transactions & Matching), then Undo again."))
            strategy = env._("A reversing entry of the payment's journal entry %(entry)s is posted today and matched "
                             "to it: the money movement is cancelled in the books.", entry=move.name)
            created = env._("New reversing journal entry, dated %(date)s; the payment is marked Cancelled.",
                            date=today)
            cancel = True
        else:
            paid = (move.is_invoice(include_receipts=True)
                    and move.payment_state not in ('not_paid', 'invoicing_legacy'))
            kind = {'out_invoice': env._("credit note"), 'out_refund': env._("invoice"),
                    'in_invoice': env._("vendor credit note"), 'in_refund': env._("vendor bill")}.get(
                move.move_type, env._("reversing journal entry"))
            cancel = not paid
            strategy = env._("A %(kind)s reversing %(doc)s in full is posted today (same lines, taxes, accounts and "
                             "currency).", kind=kind, doc=move.name)
            created = env._("New %(kind)s, dated %(date)s.", kind=kind, date=today)
            if paid:
                payments = move._get_reconciled_payments() if hasattr(move, '_get_reconciled_payments') else []
                related.append(env._("%(doc)s is already paid or partly paid (%(state)s): its payments stay where "
                                     "they are; the new %(kind)s settles what is still open on it, and the part "
                                     "already paid stays with the partner as a credit to apply or refund.",
                                     doc=move.name, kind=kind,
                                     state=dict(move._fields['payment_state']._description_selection(env)).get(
                                         move.payment_state, move.payment_state)))
                if payments:
                    related.append(env._("Linked payments: %(p)s", p=', '.join(payments.mapped('display_name'))))
            else:
                related.append(env._("%(doc)s is matched to the reversal and shows as Reversed.", doc=move.name))
        if 'nc_einvoice_state' in move._fields and move.nc_einvoice_state:
            related.append(env._("This invoice has an e-invoice: the reversal is a regular credit note and follows "
                                 "the e-invoicing workflow."))
        related.append(created)
        related.append(env._("The original event stays in the Audit Log unchanged; the reversal is recorded as new, "
                             "linked events."))
        return {'available': True, 'kind': 'reverse', 'modes': ['reverse'], 'rows': rows, 'related': related,
                'reason': '', 'hint': '', 'effect': strategy, 'strategy': 'cancel' if cancel else 'open'}

    # ------------------------------------------------------------------ apply
    @api.model
    def nc_undo_apply(self, log_id, field_names, fingerprint, mode=None):
        env = self.env
        log = env['ncollection.audit.service']._nc_log(log_id)
        record = self._nc_reversal_target(log)
        if record is None or (mode and mode != 'reverse'):
            return super().nc_undo_apply(log_id, field_names, fingerprint, mode=mode)
        analysis = self._nc_analyse(log)
        if analysis.get('kind') != 'reverse':
            return super().nc_undo_apply(log_id, field_names, fingerprint, mode=mode)
        if not isinstance(fingerprint, str):
            raise UserError(env._("Malformed request."))
        move = record if record._name == 'account.move' else record.move_id
        try:
            with mute_logger('odoo.sql_db'):
                env.cr.execute(SQL("SELECT id FROM auditlog_log WHERE id = %s FOR UPDATE NOWAIT", log.id))
                env.cr.execute(SQL("SELECT id FROM account_move WHERE id = %s FOR UPDATE NOWAIT", move.id))
        except psycopg2.errors.LockNotAvailable:
            raise UserError(env._("This document is being changed by someone else right now. Try again.")) from None
        if self._nc_fingerprint(log, analysis) != fingerprint:
            raise UserError(env._("The document changed since the preview. Review the Undo again."))
        try:
            undo = self.sudo().create({
                'original_log_id': log.id, 'original_log_ref': log.id, 'kind': 'reverse', 'user_id': env.uid,
                'model': log.model_model, 'res_id': log.res_id, 'company_id': log.nc_company_id.id,
                'field_names': '',
            })
        except psycopg2.errors.UniqueViolation:
            raise UserError(env._("This event has already been undone.")) from None
        today = fields.Date.context_today(self)
        with undo_scope(undo.id):
            reversal = move._reverse_moves(
                [{'date': today, 'invoice_date': today if move.is_invoice(include_receipts=True) else False,
                  'ref': env._("Reversal of %(doc)s (Audit Log Undo of event #%(id)s)", doc=move.name, id=log.id)}],
                cancel=analysis['strategy'] == 'cancel')
            if reversal.state == 'draft':
                reversal.action_post()
            if analysis['strategy'] != 'cancel' and move.is_invoice(include_receipts=True):
                # a paid / partly paid invoice: the reversal settles what is still OPEN on it (Odoo's own reconcile);
                # the part already paid stays a partner credit, as the preview said
                open_lines = (move.line_ids | reversal.line_ids).filtered(
                    lambda line: line.account_id.account_type in ('asset_receivable', 'liability_payable')
                    and not line.reconciled and line.account_id.reconcile)
                if len(open_lines.move_id) == 2:
                    open_lines.reconcile()
            if record._name == 'account.payment':
                # its entry is reversed: the payment itself is no longer a live receipt / payment
                record.write({'state': 'canceled'})
        undo.sudo().write({'state': 'done', 'mode': 'reverse', 'result_res_id': reversal.id,
                           'details': json.dumps({'reversal': reversal.display_name, 'original': move.display_name,
                                                  'strategy': analysis['strategy']}, default=str)})
        _logger.info("Audit Undo: event %s reversed %s by %s (uid %s)", log.id, move.display_name,
                     reversal.display_name, env.uid)
        return {'undo_id': undo.id, 'mode': 'reverse', 'result_res_id': reversal.id,
                'result_model': 'account.move', 'log_ids': undo.result_log_ids.ids}
