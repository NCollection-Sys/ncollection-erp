# -*- coding: utf-8 -*-
"""One fiscal document through several connections: who it is, what it refers to, and how an open outcome is settled.

* **Identity.** ``fiscal_key`` is environment, taxpayer, kind and number: a second living submission of it is refused
  by the database, whichever connection it would use (models/transport.py).
* **An original at another provider.** A credit note, or the correction of a refused e-invoice, may name a document
  that went through an earlier connection. The submission keeps the reference (``origin_id``); a credit note also
  needs a manager's word that the original is the right one, because the provider in use cannot look it up.
* **Taking back.** What provably never left may be submitted again, with the same number, UUID and XML, through the
  connection in use then. The old submission stays, marked as taken back.
* **Written evidence.** When a provider cannot answer (its access ended, it has no lookup), only its written statement
  settles an unknown outcome: recorded by an activation administrator, with the files, never by a timeout. The same
  for a document the provider took and later reports as refused in words its documentation leaves open."""

from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..lib.routing_policy import scope_of
from .provider_ops import MANAGER, OPERATOR
from .transport import OPEN_FLOW


class EInvoiceIdentity(models.Model):
    _inherit = 'ncollection.einvoice'

    foreign_original_confirmed_by = fields.Many2one('res.users', string='Original confirmed by', readonly=True,
                                                    copy=False)
    foreign_original_id = fields.Many2one(
        'ncollection.einvoice.submission', string='Original e-invoice', compute='_compute_foreign_original',
        help="The original e-invoice went through another connection than the one in use.")

    def _nc_fiscal_key(self, environment):
        """What makes this document THE document at the tax authority, whoever carries it."""
        self.ensure_one()
        owner, party = self.seller_tin, ''
        if self.self_billing:
            owner, party = self.buyer_tin, self.seller_tin or self.seller_trn or self.seller_endpoint_id or ''
        number = (self.invoice_number or '').strip()
        if not owner or not number:
            raise UserError(self.env._("The e-invoice has no taxpayer number or no invoice number."))
        return '|'.join((scope_of(environment), owner, party, self.document_kind or '', number))

    def _nc_original_submissions(self):
        """The last submission of the document this one credits, and of the one it corrects; each may be none. A
        corrected credit note has both."""
        self.ensure_one()
        record = self.sudo()
        credited = self.sudo().search(
            [('move_id', '=', record.move_id.reversed_entry_id.id), ('move_id', '!=', False)],
            order='revision desc', limit=1)
        return tuple(original.submission_ids.filtered(lambda sub: sub.state != 'withdrawn')[:1]
                     for original in (credited, record.supersedes_id))

    @api.depends('move_id.reversed_entry_id', 'supersedes_id', 'submission_ids')
    def _compute_foreign_original(self):
        outgoing = {provider.company_id: provider for provider in self.env[
            'ncollection.einvoice.provider'].sudo()._nc_outgoing(self.company_id)}
        for record in self:
            record.foreign_original_id = False
            if record.submission_state == 'not_submitted' and record.id:
                provider = outgoing.get(record.company_id)
                record.foreign_original_id = provider and next(
                    (original for original in record._nc_original_submissions()
                     if original and original.provider_id != provider), False)
            else:
                record.foreign_original_id = record.sudo().submission_ids[:1].origin_id

    def _nc_foreign_origin(self, provider):
        """The original of this document when it went through ANOTHER connection; refuses what is not settled."""
        self.ensure_one()
        credited, corrected = self._nc_original_submissions()
        found = credited.browse()
        for original in (credited, corrected):
            if original and original.provider_id != provider:
                self._nc_check_foreign_origin(provider, original, confirm=original == credited)
                found = found or original
        return found

    def _nc_check_foreign_origin(self, provider, original, confirm):
        if scope_of(original.environment) != scope_of(provider._nc_environment()):
            raise UserError(self.env._("The original document was exchanged in another environment (%s).",
                                       original.environment))
        if original.state in OPEN_FLOW or original.outcome_unknown:
            raise UserError(self.env._(
                "The outcome of the original document at %s is not settled yet.", original.provider_id.name))
        if confirm and not self.foreign_original_confirmed_by:
            raise UserError(self.env._(
                "The original %(number)s was sent through %(provider)s (%(document)s), not through the provider in "
                "use, which cannot look it up. An e-invoicing manager confirms the reference first.",
                number=original.einvoice_id.invoice_number, provider=original.provider_id.name,
                document=original.asp_document_id or original.idempotency_key))

    def action_confirm_foreign_original(self):
        """A manager compared the original with its evidence: this document may refer to it."""
        if not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only an e-invoicing manager can confirm the original document."))
        self._nc_require_usable()
        for record in self:
            record.check_access('write')
            original = record.foreign_original_id
            if record.submission_state != 'not_submitted' or not original:
                raise UserError(self.env._("This document refers to no original of another provider."))
            record.sudo().write({'foreign_original_confirmed_by': self.env.uid})
            record._log('foreign_original_confirmed', '%s at %s, document %s, sha256 %s' % (
                original.einvoice_id.invoice_number, original.environment, original.asp_document_id,
                original.xml_sha256))
        return True

    def action_provider_reviewed(self):
        """A manager read what the provider reported and did what it called for."""
        if not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only an e-invoicing manager can do this."))
        for record in self:
            record.check_access('write')
            sub = record.sudo().current_submission_id
            if sub.provider_ended:
                raise UserError(self.env._(
                    "The provider reports nothing further about this e-invoice, so looking at it is not enough. An "
                    "activation administrator records the provider's written statement: it was delivered, or it was "
                    "refused."))
            if sub.review_code:
                record._log('provider_reviewed', sub.review_code)
                sub.review_code = False
        return True

    def action_settle_open(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Settle by written evidence"),
                'res_model': 'ncollection.einvoice.settle.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_submission_id': self.current_submission_id.id}}


class EInvoiceSubmissionSettle(models.Model):
    _inherit = 'ncollection.einvoice.submission'

    def _nc_withdraw(self):
        """Take ONE submission back if it provably never left. False when that is not certain."""
        self.ensure_one()
        sub = self.sudo()
        if not sub._nc_lock() or sub.state not in ('queued', 'retry_wait', 'attention', 'dead') \
                or sub.outcome_unknown:
            return False
        if self.env['ncollection.einvoice.submission.send']._nc_attempt_state(sub) == 'unknown':
            return False
        sub.write({'state': 'withdrawn', 'next_attempt_at': False, 'lease_until': False})
        einvoice = sub.einvoice_id
        einvoice._transition('submission_state', 'not_submitted', 'withdrawn',
                             'never left; it was queued for %s' % sub.provider_id.name)
        einvoice.write({'locked': False})
        return True

    def _nc_claim_number(self):
        """The claim on the fiscal number of a submission of the one-provider version. A number that is already claimed
        by another living submission stays without one, for a person to look at (alert 'quarantine')."""
        self.ensure_one()
        einvoice, ended = self.einvoice_id, ('rejected', 'dead', 'withdrawn')
        superseded = bool(einvoice.superseded_by_id)
        environment = self.environment or self.provider_id.nc_bound_environment or self.provider_id._nc_environment()
        try:
            key = self.fiscal_key or einvoice._nc_fiscal_key(environment)
        except UserError:
            key = False
        if key and not superseded and self.state not in ended and self.sudo().search_count(
                [('fiscal_key', '=', key), ('superseded', '=', False), ('id', '!=', self.id),
                 ('state', 'not in', ended)], limit=1):
            einvoice._log('number_claimed_twice', 'another living submission has the same number')
            key = False
        self.write({'superseded': superseded, 'fiscal_key': key})

    def _nc_adopt(self):
        """Give a submission of the one-provider version the binding it always had."""
        self.ensure_one()
        self.write(self.provider_id._nc_binding())
        self._nc_claim_number()

    def _nc_settle(self, outcome, document_id, reference, attachments):
        """What the provider stated in writing. ``outcome``: 'held' or 'absent' for an unknown outcome, 'held' or
        'refused' for a document it took and reported on in words its documentation leaves open."""
        self.ensure_one()
        if not self.env.user.has_group(OPERATOR):
            raise AccessError(self.env._("Only an e-invoicing activation administrator can do this."))
        self.check_access('read')
        sub, einvoice = self.sudo(), self.sudo().einvoice_id
        if not (reference or '').strip() or not attachments:
            raise UserError(self.env._("Give the provider's written statement: its reference and the file."))
        if not sub._nc_lock():
            raise UserError(self.env._("This e-invoice is being worked on at this moment. Try again in a minute."))
        attachments.check_access('read')
        detail = '%s: %s' % (outcome, reference.strip()[:300])
        if sub.state == 'done':
            sub._nc_settle_taken(outcome)
            return sub._nc_keep_statement(attachments, detail)
        unknown = self.env['ncollection.einvoice.submission.send']._nc_attempt_state(sub) == 'unknown'
        if sub.state not in ('attention', 'retry_wait', 'dead') or not (unknown or sub.outcome_unknown):
            raise UserError(self.env._("The outcome of this submission is not unknown."))
        sends = self.env['ncollection.einvoice.submission.send'].sudo().search(
            [('submission_id', '=', sub.id), ('cleared_at', '=', False)])
        if outcome == 'absent':
            # in THIS transaction: the clearing and the evidence are committed together or not at all
            sends.write({'cleared_at': fields.Datetime.now(), 'cleared_reason': 'evidence'})
            sub.write({'state': 'attention', 'outcome_unknown': False, 'next_attempt_at': False})
        elif outcome == 'held' and (document_id or '').strip():
            document_id = document_id.strip()[:200]
            if self.sudo().search_count([('provider_id', '=', sub.provider_id.id),
                                         ('asp_document_id', '=', document_id)], limit=1):
                raise UserError(self.env._("That provider document already belongs to another e-invoice."))
            now = fields.Datetime.now()
            sub.write({'state': 'done', 'outcome_unknown': False, 'asp_document_id': document_id,
                       'next_attempt_at': False, 'next_poll_at': now + timedelta(minutes=1)})
            einvoice.write({'asp_reference': document_id})
            for state in ('queued', 'submitting', 'submitted', 'asp_accepted'):
                einvoice._transition('submission_state', state, 'settled_by_evidence', document_id)
        else:
            raise UserError(self.env._("Name the document the provider holds."))
        return sub._nc_keep_statement(attachments, detail)

    def _nc_settle_taken(self, outcome):
        """A document the provider took (it has an ID there) and whose end only its written word tells."""
        einvoice = self.einvoice_id
        if not (self.review_code or self.provider_ended or not einvoice.fta_evidence) \
                or einvoice.exchange_state not in ('pending', 'retrying') \
                or einvoice.mls_state == 'accepted' or einvoice.fta_state == 'reported':
            raise UserError(self.env._("The provider's own answers settle this e-invoice: nothing is left to record."))
        if outcome == 'refused':
            einvoice._transition('exchange_state', 'rejected_by_buyer_asp', 'settled_by_evidence',
                                 self.asp_document_id)
            self.next_poll_at = False
        elif outcome != 'held':
            raise UserError(self.env._("The provider took this e-invoice: it was delivered, or it was refused."))
        self.write({'review_code': False, 'provider_ended': False})

    def _nc_keep_statement(self, attachments, detail):
        einvoice = self.einvoice_id
        for file in attachments.sudo()._nc_archive_copy(einvoice):
            einvoice._log('settled_by_evidence', detail, attachment=file)
        self.provider_id._nc_note_event('evidence', detail='%s %s' % (einvoice.name, detail))
        return True
