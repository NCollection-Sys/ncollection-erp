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
  settles an unknown outcome: recorded by an activation administrator, with the file, never by a timeout."""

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

    def _nc_original_submission(self):
        """The last submission of the document this one credits or corrects, or none."""
        self.ensure_one()
        record = self.sudo()
        original = record.supersedes_id or self.sudo().search(
            [('move_id', '=', record.move_id.reversed_entry_id.id), ('move_id', '!=', False)],
            order='revision desc', limit=1)
        return original.submission_ids.filtered(lambda sub: sub.state != 'withdrawn')[:1]

    @api.depends('move_id.reversed_entry_id', 'supersedes_id', 'submission_ids')
    def _compute_foreign_original(self):
        outgoing = {provider.company_id: provider for provider in self.env[
            'ncollection.einvoice.provider'].sudo()._nc_outgoing(self.company_id)}
        for record in self:
            record.foreign_original_id = False
            if record.submission_state == 'not_submitted' and record.id:
                original, provider = record._nc_original_submission(), outgoing.get(record.company_id)
                if original and provider and original.provider_id != provider:
                    record.foreign_original_id = original
            else:
                record.foreign_original_id = record.sudo().submission_ids[:1].origin_id

    def _nc_foreign_origin(self, provider):
        """The original of this document when it went through ANOTHER connection; refuses what is not settled."""
        self.ensure_one()
        original = self._nc_original_submission()
        if not original or original.provider_id == provider:
            return original.browse()
        if scope_of(original.environment) != scope_of(provider._nc_environment()):
            raise UserError(self.env._("The original document was exchanged in another environment (%s).",
                                       original.environment))
        if original.state in OPEN_FLOW or original.outcome_unknown:
            raise UserError(self.env._(
                "The outcome of the original document at %s is not settled yet.", original.provider_id.name))
        if not self.supersedes_id and not self.foreign_original_confirmed_by:
            raise UserError(self.env._(
                "The original %(number)s was sent through %(provider)s (%(document)s), not through the provider in "
                "use, which cannot look it up. An e-invoicing manager confirms the reference first.",
                number=original.einvoice_id.invoice_number, provider=original.provider_id.name,
                document=original.asp_document_id or original.idempotency_key))
        return original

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

    def _nc_adopt(self):
        """Give a submission of the one-provider version the binding it always had. Never invents one: a number that
        is already claimed by another living submission stays without a claim, for a person to look at."""
        self.ensure_one()
        provider, einvoice = self.provider_id, self.einvoice_id
        vals = dict(provider._nc_binding(), superseded=bool(einvoice.superseded_by_id))
        if not self.environment:
            vals['environment'] = provider.nc_bound_environment
        try:
            key = einvoice._nc_fiscal_key(self.environment or provider.nc_bound_environment)
        except UserError:
            key = False
        living = not vals['superseded'] and self.state not in ('rejected', 'dead', 'withdrawn')
        if key and living and self.sudo().search_count(
                [('fiscal_key', '=', key), ('superseded', '=', False), ('id', '!=', self.id),
                 ('state', 'not in', ('rejected', 'dead', 'withdrawn'))], limit=1):
            einvoice._log('number_claimed_twice', 'another living submission has the same number')
            key = False
        self.write(dict(vals, fiscal_key=key))

    def _nc_settle(self, outcome, document_id, reference, attachment):
        """An unknown outcome, settled by what the provider stated in writing. ``outcome``: 'held' or 'absent'."""
        self.ensure_one()
        if not self.env.user.has_group(OPERATOR):
            raise AccessError(self.env._("Only an e-invoicing activation administrator can do this."))
        self.check_access('read')
        sub, einvoice = self.sudo(), self.sudo().einvoice_id
        if not (reference or '').strip() or not attachment:
            raise UserError(self.env._("Give the provider's written statement: its reference and the file."))
        if not sub._nc_lock():
            raise UserError(self.env._("This e-invoice is being worked on at this moment. Try again in a minute."))
        unknown = self.env['ncollection.einvoice.submission.send']._nc_attempt_state(sub) == 'unknown'
        if sub.state not in ('attention', 'retry_wait', 'dead') or not (unknown or sub.outcome_unknown):
            raise UserError(self.env._("The outcome of this submission is not unknown."))
        sends = self.env['ncollection.einvoice.submission.send'].sudo().search(
            [('submission_id', '=', sub.id), ('cleared_at', '=', False)])
        detail = '%s: %s' % (outcome, reference.strip()[:300])
        attachment.check_access('read')
        attachment = attachment.sudo()._nc_archive_copy(einvoice)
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
        einvoice._log('settled_by_evidence', detail, attachment=attachment)
        sub.provider_id._nc_note_event('evidence', detail='%s %s' % (einvoice.name, detail))
        return True
