# -*- coding: utf-8 -*-
"""The provider-independent transport engine: submission, retries, polling, callbacks, confirmations.

The ASP is reached ONLY through an adapter (lib/adapter_contract.py); nothing here knows a provider's URL, format or
credentials. What this file owns:

* **One submission per document revision.** ``ncollection.einvoice.submission`` carries the contract's idempotency key
  under a database UNIQUE constraint, so two workers, a double click or a retried job can never create a second legal
  submission of the same revision.
* **No blind second send.** Not every ASP honours an idempotency key. So the intent to send is COMMITTED before the
  provider is called (``ncollection.einvoice.submission.send``, its own transaction), and it stays open until it is
  proven that the provider stored nothing. While an intent is open (a timeout, a 5xx, an unreadable answer, a worker
  killed mid-send) the next run does not send: it ASKS the provider (``find_submission``). Found: its state is
  recovered. Proven absent, and older than ``RECONCILE_GRACE`` (a provider may still be storing it): sent again. No
  answer: an administrator is called; the document is never declared failed, so it cannot be corrected into a second
  fiscal document either.
* **One connection for ever.** A submission belongs to the connection, account and generation it was queued for
  (models/connection.py). It is sent only while exactly that route is in use, asked about only there, and never
  handed to another provider: a document that never left may be TAKEN BACK by a person and submitted anew.
* **One fiscal document.** The same number of the same taxpayer has one living submission, whatever connection,
  company record or e-invoice record it came from: a database index says so (``fiscal_key``).
* **Mutual exclusion.** A job locks its submission row (``FOR NO KEY UPDATE NOWAIT``) before calling the adapter; a
  second worker that finds the row locked does nothing.
* **Retries.** Only a TRANSIENT failure is retried, with the backoff of lib/backoff.py (exponential, capped,
  Retry-After honoured). After ``MAX_ATTEMPTS`` the submission is a dead letter: final, visible, never retried by
  itself. Credentials or configuration refused: nothing retries until an administrator acts.
* **Events.** Every provider event (callback or poll) is stored once, keyed on (provider, message id), whatever
  arrives twice. An event that cannot apply YET (it arrived before the event it follows) is kept PENDING and applied
  as soon as the document reaches the state it needs; a stale or conflicting one is kept for audit and ignored.
* **Confirmations are the ASP's.** The Tax Data Document and the FTA report are the ASP's acts (Guidelines V2.1 §5.1);
  the engine stores the ASP's confirmation (``fta`` events) and the message level status (``mls`` events) on their own
  state dimensions, never on the business state of the invoice.

Work that waits on a provider runs in queue_job on the ``einvoice`` channel, never in a cron thread
(DESIGN_CRON_AND_QUEUE_TOPOLOGY.md §2): the crons here only ENQUEUE.
"""

import hashlib
import json
import logging
from dataclasses import replace
from datetime import timedelta

import psycopg2

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..lib import adapter_contract as contract
from ..lib import backoff, issues
from ..lib import routing_policy as policy
from ..lib.routing_policy import LISTENING_DOMAIN, OUTGOING, scope_of
from .guards import without_unsafe_defaults

_logger = logging.getLogger(__name__)

CHANNEL = 'root.einvoice'
SERVICE_USER_XMLID = 'ncollection_uae_einvoicing.user_einvoice_service'
POLL_INTERVAL = timedelta(minutes=15)
LEASE = timedelta(minutes=10)
RECONCILE_GRACE = timedelta(minutes=15)
# one "not here" proves nothing: a list may lag behind. It takes two, this far apart, the last one after the grace
ABSENCE_CHECKS, ABSENCE_SPACING = 2, timedelta(minutes=5)
PRIORITY_SUBMIT, PRIORITY_INBOUND, PRIORITY_STATUS = 10, 15, 20  # the queue runs the lowest number first
# how often an accepted document is polled while something is still open: quickly at first (the company's own setting,
# POLL_INTERVAL by default), then less and less. After the last step only the Refresh button (or a callback) reads it
POLL_SCHEDULE = (
    (timedelta(days=1), timedelta(0)),
    (timedelta(days=7), timedelta(hours=2)),
    (timedelta(days=45), timedelta(hours=24)),
    (timedelta(days=90), timedelta(days=7)),  # an answer that is very late is still found by itself
)

SUBMISSION_FLOW = [
    ('queued', 'Queued'),
    ('in_flight', 'Sending'),
    ('retry_wait', 'Waiting to retry'),
    ('attention', 'Needs an administrator'),
    ('done', 'Accepted by the ASP'),
    ('rejected', 'Rejected by the ASP'),
    ('dead', 'Failed (final)'),
    ('withdrawn', 'Taken back, never sent'),
]
OPEN_FLOW = ('queued', 'in_flight', 'retry_wait', 'attention')

# event (kind, status) -> (einvoice dimension, target state). Anything else is stored and ignored.
EVENT_MAP = {
    ('submission', 'accepted'): ('submission_state', 'asp_accepted'),
    ('submission', 'rejected'): ('submission_state', 'asp_rejected'),
    ('exchange', 'retrying'): ('exchange_state', 'retrying'),
    ('exchange', 'delivered'): ('exchange_state', 'delivered'),
    ('exchange', 'rejected'): ('exchange_state', 'rejected_by_buyer_asp'),
    ('exchange', 'report_only'): ('exchange_state', 'report_only'),
    ('fta', 'tdd_available'): ('fta_state', 'tdd_available'),
    ('fta', 'reported'): ('fta_state', 'reported'),
    ('fta', 'report_failed'): ('fta_state', 'report_failed'),
    ('fta', 'not_applicable'): ('fta_state', 'not_applicable'),
    ('mls', 'AP'): ('mls_state', 'accepted'),
    ('mls', 'AB'): ('mls_state', 'acknowledged'),
    ('mls', 'RE'): ('mls_state', 'rejected'),
    ('mls', 'not_applicable'): ('mls_state', 'not_applicable'),
    ('buyer_response', 'AB'): ('business_state', 'acknowledged'),
    ('buyer_response', 'IP'): ('business_state', 'in_process'),
    ('buyer_response', 'UQ'): ('business_state', 'under_query'),
    ('buyer_response', 'CA'): ('business_state', 'conditionally_accepted'),
    ('buyer_response', 'AP'): ('business_state', 'accepted'),
    ('buyer_response', 'RE'): ('business_state', 'rejected'),
    ('buyer_response', 'PD'): ('business_state', 'paid'),
}
# a confirmation about the document's journey needs the ASP to have the document first
NEEDS_ACCEPTED = {'exchange_state', 'fta_state', 'mls_state', 'business_state'}
# metadata keys an event may carry onto the e-invoice (reference fields only; never free text into a state)
REFERENCE_KEYS = {'exchange_reference': 'exchange_reference', 'fta_reference': 'fta_reference',
                  'tdd_reference': 'tdd_reference'}


# where a submission belongs and what it is: written once
BINDING = {'einvoice_id', 'provider_id', 'environment', 'route_generation', 'account_key', 'tenant_key', 'revision',
           'xml_sha256', 'idempotency_key', 'correlation_id', 'fiscal_key', 'origin_id'}


def _safe_text(value, limit=500):
    return (value or '')[:limit]


class EInvoiceSubmission(models.Model):
    _name = 'ncollection.einvoice.submission'
    _description = 'UAE e-invoice ASP submission'
    _order = 'id desc'
    _rec_name = 'idempotency_key'

    einvoice_id = fields.Many2one(
        'ncollection.einvoice', required=True, ondelete='restrict', index=True, readonly=True)
    company_id = fields.Many2one(related='einvoice_id.company_id', store=True, index=True)
    provider_id = fields.Many2one('ncollection.einvoice.provider', required=True, ondelete='restrict', readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    xml_sha256 = fields.Char(required=True, readonly=True)
    idempotency_key = fields.Char(required=True, readonly=True, index=True)
    correlation_id = fields.Char(required=True, readonly=True, index=True)
    state = fields.Selection(SUBMISSION_FLOW, default='queued', required=True, readonly=True, index=True)
    attempt_count = fields.Integer(readonly=True)
    next_attempt_at = fields.Datetime(readonly=True, index=True)
    last_attempt_at = fields.Datetime(readonly=True)
    lease_until = fields.Datetime(readonly=True)
    last_polled_at = fields.Datetime(readonly=True)
    last_synced_at = fields.Datetime(
        string='Status last read', readonly=True, help="The last status read the provider answered.")
    asp_document_id = fields.Char(readonly=True, index=True)
    received_at = fields.Char(string='Received by the ASP at', readonly=True)
    duplicate_seen = fields.Boolean(readonly=True, help="The ASP recognised a repeated send of the same key.")
    error_category = fields.Char(readonly=True)
    error_code = fields.Char(readonly=True)
    error_message = fields.Char(readonly=True)
    http_status = fields.Integer(readonly=True)
    attempt_ids = fields.One2many('ncollection.einvoice.submission.attempt', 'submission_id', readonly=True)
    outcome_unknown = fields.Boolean(
        readonly=True, help="The answer to the last send was lost. The ASP is asked whether it holds the document "
        "before anything is sent again.")
    restarted_at_attempt = fields.Integer(readonly=True, help="Retries are counted from the last manual restart.")
    next_poll_at = fields.Datetime(readonly=True, index=True)
    poll_failures = fields.Integer(readonly=True, help="Status reads that failed since the last one that worked.")
    environment = fields.Char(
        readonly=True, help="The provider and the environment (sandbox, production) this document was submitted to. "
        "It is never sent to, or asked of, another one.")

    # --- what it was bound to when it was queued (see _nc_bound_route); it never changes
    route_generation = fields.Integer(readonly=True, required=True, default=0)
    account_key = fields.Char(readonly=True)
    tenant_key = fields.Char(readonly=True)
    fiscal_key = fields.Char(readonly=True, index=True, help="Environment, taxpayer, kind and number.")
    superseded = fields.Boolean(readonly=True, help="A correction with a new identity took its place.")
    origin_id = fields.Many2one(
        'ncollection.einvoice.submission', string='Original, sent through another connection', readonly=True,
        ondelete='restrict')
    provider_status = fields.Char(string="Status at the provider", readonly=True)
    awaiting_send = fields.Boolean(readonly=True, help="The provider holds it and did not send it on yet.")
    provider_ended = fields.Boolean(readonly=True, help="The provider reports nothing further, and its last word "
                                    "needs a decision by written evidence.")
    review_code = fields.Char(string='The provider reported', readonly=True, help="Something its documentation does "
                              "not explain well enough to change a state of the e-invoice.")
    absence_checks = fields.Integer(readonly=True, help="How often in a row the ASP said it does not hold it.")
    absence_checked_at = fields.Datetime(readonly=True)

    _key_unique = models.UniqueIndex("(idempotency_key) WHERE state <> 'withdrawn'",
                                     'A document revision is submitted once.')
    _fiscal_unique = models.UniqueIndex(
        "(fiscal_key) WHERE fiscal_key IS NOT NULL AND superseded IS NOT TRUE "
        "AND state NOT IN ('rejected', 'dead', 'withdrawn')",
        'An e-invoice with this number was already submitted for this taxpayer.')
    _correlation_unique = models.Constraint('unique(correlation_id)', 'A correlation id identifies one submission.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("Submissions are created by the e-invoicing engine only."))
        return super(EInvoiceSubmission, without_unsafe_defaults(self, ())).create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._("Submissions are written by the e-invoicing engine only."))
        for name in BINDING & set(vals):
            for submission in self:
                old = submission[name]
                old = old.id if isinstance(old, models.BaseModel) else old
                if old and old != vals[name]:  # also for the engine itself: evidence is not re-addressed
                    raise UserError(self.env._("What a submission was sent as, and where, never changes."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _nc_never_delete(self):
        raise UserError(self.env._("ASP submissions are part of the regulated archive and are never deleted."))


class EInvoiceSubmissionAttempt(models.Model):
    _name = 'ncollection.einvoice.submission.attempt'
    _description = 'UAE e-invoice ASP submission attempt (append-only)'
    _order = 'id'

    submission_id = fields.Many2one('ncollection.einvoice.submission', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='submission_id.company_id', store=True, index=True)
    at = fields.Datetime(default=fields.Datetime.now, readonly=True)
    number = fields.Integer(readonly=True)
    outcome = fields.Char(readonly=True, required=True)
    error_category = fields.Char(readonly=True)
    error_code = fields.Char(readonly=True)
    http_status = fields.Integer(readonly=True)
    response_sha256 = fields.Char(readonly=True)
    retry_at = fields.Datetime(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("Submission attempts are written by the e-invoicing engine only."))
        return super(EInvoiceSubmissionAttempt, without_unsafe_defaults(self, ())).create(vals_list)

    def write(self, vals):
        if vals:
            raise UserError(self.env._("Submission attempts are append-only."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _nc_append_only(self):
        raise UserError(self.env._("Submission attempts are append-only."))


class EInvoiceSubmissionSend(models.Model):
    """The intent to call the provider, committed BEFORE the call in its own transaction, so that a worker killed
    mid-send, or a transaction rolled back after the provider answered, still leaves proof that a document may exist.

    Open = ``cleared_at`` empty. An intent is cleared only by a fact about the provider (it refused the request, or it
    was asked and does not hold the document), which stays true whatever happens to the job's own transaction; that is
    why clearing, too, is committed on its own."""

    _name = 'ncollection.einvoice.submission.send'
    _description = 'UAE e-invoice ASP send intent'
    _order = 'id'

    submission_id = fields.Many2one('ncollection.einvoice.submission', required=True, ondelete='restrict', index=True,
                                    readonly=True)
    company_id = fields.Many2one(related='submission_id.company_id', store=True, index=True)
    at = fields.Datetime(default=fields.Datetime.now, required=True, readonly=True)
    number = fields.Integer(readonly=True)
    cleared_at = fields.Datetime(readonly=True)
    cleared_reason = fields.Char(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("Send intents are written by the e-invoicing engine only."))
        return super(EInvoiceSubmissionSend, without_unsafe_defaults(self, ())).create(vals_list)

    def write(self, vals):
        if not self.env.su or set(vals) - {'cleared_at', 'cleared_reason'}:
            raise UserError(self.env._("Send intents are written by the e-invoicing engine only."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _nc_never_delete(self):
        raise UserError(self.env._("ASP submissions are part of the regulated archive and are never deleted."))

    # Every method below uses its own cursor: it must read what other workers committed (the job's own transaction is
    # REPEATABLE READ and may predate it) and commit whatever happens to the job afterwards.
    @api.model
    def _nc_open_since(self, submission):
        """When the latest still-open send of ``submission`` started, or None."""
        with self.env.registry.cursor() as cr:
            cr.execute('SELECT max(at) FROM ncollection_einvoice_submission_send '
                       'WHERE submission_id = %s AND cleared_at IS NULL', (submission.id,))
            return cr.fetchone()[0]

    @api.model
    def _nc_attempt_state(self, submission):
        """In the words of lib/routing_policy.py, from what every worker committed."""
        with self.env.registry.cursor() as cr:
            cr.execute('SELECT count(*), count(*) FILTER (WHERE cleared_at IS NULL) '
                       'FROM ncollection_einvoice_submission_send WHERE submission_id = %s', (submission.id,))
            sent, still_open = cr.fetchone()
        return 'unknown' if still_open else 'confirmed_absent' if sent else 'never_attempted'

    @api.model
    def _nc_open(self, submission, number):
        with self.env.registry.cursor() as cr:
            self.with_env(self.env(cr=cr)).sudo().create({'submission_id': submission.id, 'number': number})

    @api.model
    def _nc_clear(self, submission, reason):
        with self.env.registry.cursor() as cr:
            Send = self.with_env(self.env(cr=cr)).sudo()
            Send.search([('submission_id', '=', submission.id), ('cleared_at', '=', False)]).write(
                {'cleared_at': fields.Datetime.now(), 'cleared_reason': _safe_text(reason, 64)})


class EInvoiceEvent(models.Model):
    """One provider event, stored exactly once. The payload itself is never stored: its sha256 and the normalised
    fields are, so a forged or replayed event can be proven against the provider's own record."""

    _name = 'ncollection.einvoice.event'
    _description = 'UAE e-invoice provider event'
    _order = 'id'

    provider_id = fields.Many2one('ncollection.einvoice.provider', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='provider_id.company_id', store=True, index=True)
    source = fields.Selection([('callback', 'Callback'), ('poll', 'Status poll'), ('submit', 'Submission answer')],
                              required=True, readonly=True)
    message_id = fields.Char(required=True, readonly=True)
    kind = fields.Char(required=True, readonly=True)
    status = fields.Char(required=True, readonly=True)
    correlation_id = fields.Char(readonly=True, index=True)
    asp_document_id = fields.Char(readonly=True, index=True)
    occurred_at = fields.Char(readonly=True)
    payload_sha256 = fields.Char(readonly=True)
    metadata_json = fields.Text(readonly=True)
    einvoice_id = fields.Many2one('ncollection.einvoice', readonly=True, ondelete='restrict', index=True)
    state = fields.Selection(
        [('pending', 'Waiting for an earlier event'), ('applied', 'Applied'), ('ignored', 'Kept, not applied'),
         ('orphan', 'No matching e-invoice')],
        default='pending', required=True, readonly=True, index=True)
    note = fields.Char(readonly=True)
    applied_at = fields.Datetime(readonly=True)

    _message_unique = models.Constraint('unique(provider_id, message_id)', 'A provider event is recorded once.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("Provider events are recorded by the e-invoicing engine only."))
        return super(EInvoiceEvent, without_unsafe_defaults(self, ())).create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._("Provider events are recorded by the e-invoicing engine only."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _nc_never_delete(self):
        raise UserError(self.env._("Provider events are part of the regulated archive and are never deleted."))


class EInvoiceTransport(models.Model):
    _inherit = 'ncollection.einvoice'

    submission_ids = fields.One2many('ncollection.einvoice.submission', 'einvoice_id', readonly=True)
    event_ids = fields.One2many('ncollection.einvoice.event', 'einvoice_id', readonly=True)
    current_submission_id = fields.Many2one('ncollection.einvoice.submission', compute='_compute_current_submission')
    transport_state = fields.Selection(SUBMISSION_FLOW, related='current_submission_id.state', string='Transport')
    transport_environment = fields.Char(related='current_submission_id.environment', string='Submitted to')
    is_test_environment = fields.Boolean(string='Test environment', compute='_compute_is_test_environment')
    transport_attempts = fields.Integer(related='current_submission_id.attempt_count')
    transport_next_attempt = fields.Datetime(related='current_submission_id.next_attempt_at')
    transport_error = fields.Char(related='current_submission_id.error_message')
    transport_provider_status = fields.Char(related='current_submission_id.provider_status')
    transport_review_code = fields.Char(related='current_submission_id.review_code')
    transport_provider_ended = fields.Boolean(related='current_submission_id.provider_ended')
    transport_outcome_unknown = fields.Boolean(related='current_submission_id.outcome_unknown')
    correlation_id = fields.Char(related='current_submission_id.correlation_id')

    @api.depends('submission_ids')
    def _compute_current_submission(self):
        for record in self:
            record.current_submission_id = record.submission_ids[:1]

    @api.depends('current_submission_id.environment', 'company_id')
    def _compute_is_test_environment(self):
        """Sent to a sandbox, or about to be: such a document is never issued, and the screen must say so."""
        providers = {provider.company_id: provider._nc_is_test() for provider in self.env[
            'ncollection.einvoice.provider'].sudo()._nc_outgoing(self.company_id)}
        for record in self:
            sent_to = record.sudo().current_submission_id.environment
            record.is_test_environment = (
                sent_to.endswith(':sandbox') if sent_to else providers.get(record.company_id, False))

    def _nc_awaits_provider(self):
        """Something about this accepted document may still change at the provider."""
        self.ensure_one()
        if self.mls_state == 'rejected' or self.exchange_state == 'rejected_by_buyer_asp':
            return self.fta_state in ('pending', 'tdd_available')  # refused by the buyer's side, reported all the same
        return (
            self.exchange_state in ('pending', 'retrying')
            or self.mls_state in ('pending', 'acknowledged')
            or self.fta_state in ('pending', 'tdd_available', 'report_failed')
        )

    # ------------------------------------------------------------------ helpers
    def _nc_archive_artifacts(self, artifacts):
        """Keep what the provider made from this document (the Tax Data Document), byte for byte, once per content.
        The history row carries the file into the evidence package; nothing about a state is concluded from it."""
        self.ensure_one()
        for kind, raw in artifacts or ():
            if kind != 'tdd' or not raw:
                continue
            digest = hashlib.sha256(raw).hexdigest()
            current = self.sudo().tdd_attachment_id
            if current and hashlib.sha256(current.raw or b'').hexdigest() == digest:
                continue
            attachment = self.env['ir.attachment'].sudo().create({
                'name': '%s-tdd.xml' % self.name.replace('/', '-'), 'raw': raw, 'mimetype': 'application/xml',
                'res_model': self._name, 'res_id': self.id})
            self.sudo().write({'tdd_attachment_id': attachment.id})
            self._log('tdd_archived', 'sha256 %s' % digest, attachment=attachment)

    def _nc_service_user(self, company):
        """The inactive service account the adapter runs as: it alone may decrypt a provider credential. Inactive, so
        it can never sign in and holds no plan seat; it is given the document's company so company rules apply."""
        user = self.env.ref(SERVICE_USER_XMLID).sudo()
        if company not in user.company_ids:
            user.write({'company_ids': [(4, company.id)]})
        return user

    def _nc_provider(self):
        self.ensure_one()
        provider = self.env['ncollection.einvoice.provider'].sudo()._nc_outgoing(self.company_id)
        if not provider or not provider.adapter:
            raise UserError(self.env._("No ASP is in use for %s. An e-invoicing activation administrator puts a "
                                       "connection to use.", self.company_id.name))
        return provider

    def _nc_adapter(self, provider):
        user = self._nc_service_user(provider.company_id)
        return self.env['ncollection.einvoice.adapter'].with_user(user).with_company(provider.company_id)\
            ._nc_adapter_for(provider)

    # ------------------------------------------------------------------ the user's action
    def action_submit(self):
        """Queue an officially validated e-invoice for its ASP. Idempotent: a revision is queued once."""
        self._nc_require_usable()
        for record in self:
            if record.local_state != 'validated':
                raise UserError(self.env._("Only an officially validated e-invoice can be submitted."))
            if record.submission_state != 'not_submitted':
                raise UserError(self.env._("This e-invoice was already submitted."))
            record._nc_require_current_release()
            # the document may have been reset, changed and posted again since it was validated
            record._nc_freeze_move()
            record._nc_require_unchanged()
            engine = record.sudo()
            self.env['ncollection.einvoice.config']._nc_hold_intake(record.company_id)
            provider = engine._nc_provider()
            if provider.nc_link_state != 'active':
                raise UserError(self.env._("The service provider of %s is being changed.", record.company_id.name))
            request = self.env['ncollection.einvoice.adapter'].sudo()._nc_submission_request(engine)
            provider._nc_require_live()
            provider._nc_require_capability(request)
            origin = engine._nc_foreign_origin(provider)
            # what this transaction corrected or withdrew frees its number before the index is asked
            self.env['ncollection.einvoice.submission'].flush_model()
            existing = self.env['ncollection.einvoice.submission'].sudo().search(
                [('idempotency_key', '=', request.idempotency_key), ('state', '!=', 'withdrawn')], limit=1)
            if existing:
                continue
            submission = self.env['ncollection.einvoice.submission'].sudo().create({
                'einvoice_id': record.id, 'provider_id': provider.id, 'revision': record.revision,
                'xml_sha256': request.xml_sha256, 'idempotency_key': request.idempotency_key,
                'correlation_id': request.correlation_id, 'next_attempt_at': fields.Datetime.now(),
                'environment': provider._nc_environment(), 'origin_id': origin.id,
                'fiscal_key': engine._nc_fiscal_key(provider._nc_environment()),
                **provider._nc_binding(),
            })
            engine._transition('submission_state', 'queued', 'submission_queued',
                               'correlation %s' % submission.correlation_id)
            submission._nc_enqueue()
        return True

    def _nc_freeze_move(self):
        """A change of the accounting document that runs at this moment must not pass unseen. A real UPDATE, not a
        ``SELECT ... FOR UPDATE``: under REPEATABLE READ only an update makes the other transaction (a reset to draft,
        a cancellation) fail to serialize and start again, and then it meets the lock of a submitted document."""
        self.env.cr.execute('UPDATE account_move SET write_date = write_date WHERE id IN %s',
                            (tuple(self.move_id.ids),))

    def action_retry_submission(self):
        """A manager's restart of a submission that needs an administrator (credentials, configuration, an answer that
        stayed unknown) or that ended without the ASP ever storing the document. An open send is still reconciled
        first. A failed one released the accounting document, so it must still say what the archived XML says."""
        if not self.env.user.has_group('ncollection_uae_einvoicing.group_einvoice_manager'):
            raise UserError(self.env._("Only an e-invoicing manager can restart a submission."))
        for record in self:
            record._nc_require_usable()
            submission = record.sudo().current_submission_id
            submission.provider_id._nc_require_live()
            if submission.state not in ('attention', 'dead') or record.superseded_by_id:
                raise UserError(self.env._("Only a submission waiting for an administrator can be restarted."))
            provider = submission.provider_id
            if not submission.outcome_unknown and (  # an unknown one is only asked about, and that is always allowed
                    provider.nc_link_state not in OUTGOING
                    or submission.route_generation != provider.nc_generation):
                raise UserError(self.env._(
                    "This e-invoice was queued for a connection that is not in use any more, so it cannot be sent. An "
                    "activation administrator takes it back on that connection; then submit it again."))
            if submission.state == 'dead':
                record._nc_freeze_move()
                record._nc_require_unchanged()
                record.sudo()._transition('submission_state', 'queued', 'restarted')
            self.env['ncollection.einvoice.health']._nc_release(submission.provider_id)
            submission.sudo().write({'state': 'retry_wait', 'next_attempt_at': fields.Datetime.now(),
                                     'restarted_at_attempt': submission.attempt_count})
            record.sudo()._log('submission_restarted', 'by an administrator')
            submission._nc_enqueue()
        return True

    def action_poll_status(self):
        self._nc_require_usable()
        for record in self:
            submission = record.sudo().current_submission_id
            if not submission.asp_document_id:
                raise UserError(self.env._("The ASP has not acknowledged this document yet."))
            submission._nc_enqueue_poll()
        return True


class EInvoiceSubmissionEngine(models.Model):
    _inherit = 'ncollection.einvoice.submission'

    # ------------------------------------------------------------------ queueing (no network)
    def _nc_enqueue(self):
        # a company with many documents waiting steps behind one with a few (never behind receiving or status reads)
        waiting = {provider: self.sudo().search_count(
            [('provider_id', '=', provider.id), ('state', 'in', ('queued', 'retry_wait'))], limit=100)
            for provider in self.provider_id}
        for submission in self:
            behind = min(waiting[submission.provider_id] // 25, PRIORITY_INBOUND - PRIORITY_SUBMIT - 1)
            eta = submission.next_attempt_at
            submission.with_company(submission.company_id).with_delay(
                channel=CHANNEL, priority=PRIORITY_SUBMIT + behind,
                eta=eta if eta and eta > fields.Datetime.now() else None,
                description='E-invoice submit %s' % submission.einvoice_id.name,
                identity_key='nc-einv-submit-%s-%s-%d' % (
                    submission.idempotency_key, submission.id, submission.attempt_count),
            )._nc_job_submit()

    def _nc_enqueue_poll(self):
        for submission in self:
            submission.with_company(submission.company_id).with_delay(
                channel=CHANNEL, priority=PRIORITY_STATUS,
                description='E-invoice status %s' % submission.einvoice_id.name,
                identity_key='nc-einv-poll-%s-%s' % (submission.idempotency_key, submission.id),
            )._nc_job_poll()

    @api.model
    def _nc_cron_enqueue_due(self):
        """Cron: enqueue due retries, status polls and, should one ever be left, expired leases. Enqueues only.

        A worker that dies mid-send rolls its own transaction back: the row is still queued, and the committed send
        intent makes the next run ask the ASP first."""
        now = fields.Datetime.now()
        Sub = self.sudo()
        for stale in Sub.search([('state', '=', 'in_flight'), ('lease_until', '<', now)]):
            stale.write({'state': 'retry_wait', 'next_attempt_at': now, 'lease_until': False})
            stale.einvoice_id._log(
                'lease_expired', 'a worker stopped mid-send; the ASP is asked before anything is sent')
        due = Sub.search([('state', 'in', ('queued', 'retry_wait')), ('next_attempt_at', '<=', now)])
        providers = due.provider_id.filtered(lambda provider: provider._nc_ready())
        due.filtered(lambda sub: sub.provider_id in providers)._nc_enqueue()
        # company by company, each with its own share: one company's thousands never hold up another's few. What does
        # not fit is still due at the next run, the longest waiting first
        for provider in self.env['ncollection.einvoice.provider'].sudo().search(
                [('adapter', '!=', False)] + LISTENING_DOMAIN):
            if self.env['ncollection.einvoice.health']._nc_held_until(provider):
                continue
            Sub.search([
                ('provider_id', '=', provider.id), ('state', '=', 'done'), ('asp_document_id', '!=', False),
                ('next_poll_at', '<=', now),
            ], order='next_poll_at', limit=provider._nc_poll_batch())._nc_enqueue_poll()
        return True

    # ------------------------------------------------------------------ the jobs (these call the provider)
    def _nc_lock(self):
        """Lock this row for the transaction, or return False when another worker holds it."""
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute(
                    # NO KEY: the send intent, written from its own transaction, references this row
                    'SELECT id FROM ncollection_einvoice_submission WHERE id = %s FOR NO KEY UPDATE NOWAIT',
                    (self.id,))
        except psycopg2.errors.LockNotAvailable:
            return False
        self.invalidate_recordset()
        return True

    def _nc_job_submit(self):
        """Send one submission. Safe to run any number of times, concurrently or after a crash."""
        self.ensure_one()
        sub = self.sudo()
        if not sub._nc_lock():
            return 'locked by another worker'
        now = fields.Datetime.now()
        if sub.state not in ('queued', 'retry_wait') or (sub.next_attempt_at and sub.next_attempt_at > now):
            return 'nothing to do (%s)' % sub.state
        if not sub.provider_id._nc_ready():
            return 'switched off'  # it stays queued: the cron enqueues it again once e-invoicing is back on
        # held until this transaction ends: the provider of a company is never changed under a document on its way
        route = self.env['ncollection.einvoice.route']._nc_hold(sub.company_id, scope_of(sub.environment))
        health = self.env['ncollection.einvoice.health']
        held = health._nc_held_until(sub.provider_id, ('authentication', 'rate_limited'))
        if held:
            sub.next_attempt_at = held  # nobody is asked and no attempt is spent
            return 'held'
        sends = self.env['ncollection.einvoice.submission.send']
        # read before anything that can fail: while an earlier send is open EVERY failure below leaves its outcome
        # unknown. If it cannot be read the job fails here, with nothing written and nothing sent
        since = sends._nc_open_since(sub)
        einvoice = sub.einvoice_id
        if einvoice.submission_state == 'transient_failure':
            einvoice._transition('submission_state', 'queued', 'retry')
        number = sub.attempt_count + 1
        sub.write({'state': 'in_flight', 'attempt_count': number, 'last_attempt_at': now, 'lease_until': now + LEASE})
        einvoice._transition('submission_state', 'submitting', 'submitting', 'attempt %d' % number)
        # without an open send nothing has left until the new intent is committed: a failure before it is certain
        result, called, reconciling = None, bool(since), bool(since)
        try:
            sub._nc_require_destination()
            if not since:
                sub._nc_require_route(route)
            adapter = einvoice._nc_adapter(sub.provider_id)
            request = self.env['ncollection.einvoice.adapter'].sudo()._nc_submission_request(einvoice)
            request = contract.SubmissionRequest(**{**request.__dict__, 'correlation_id': sub.correlation_id})
            if request.idempotency_key != sub.idempotency_key:
                raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'document-changed',
                                            'the archived XML is not the one that was queued')
            if since:
                result = sub._nc_reconcile(adapter, request, since, sends)
            if result is None:
                called = reconciling = False
                sub._nc_require_route(route)  # asking is always allowed, sending only while this route is in use
                sends._nc_open(sub, number)
                called = True
                result = adapter.submit(request)
        except contract.AdapterError as exc:
            result = contract.SubmissionResult(status='failed', correlation_id=sub.correlation_id,
                                               idempotency_key=sub.idempotency_key, error=exc,
                                               not_stored=not called)
        except Exception as exc:  # noqa: BLE001 - an adapter bug is a transient failure, never an unhandled job crash
            _logger.exception('ASP adapter raised during submit of %s', einvoice.name)
            result = contract.SubmissionResult(
                status='failed', correlation_id=sub.correlation_id, idempotency_key=sub.idempotency_key,
                error=contract.AdapterError(contract.ErrorCategory.TRANSIENT, type(exc).__name__, 'adapter failure'),
                not_stored=not called)
        outcome = sub._nc_apply_result(result, number, reconciling)
        health._nc_note(sub.provider_id, result.error)
        return outcome

    def _nc_bound_route(self):
        """The route this submission was queued for, from its own columns."""
        self.ensure_one()
        return policy.Route(self.tenant_key or '', self.company_id.id, scope_of(self.environment),
                            self.provider_id.id, (self.environment or '').split(':')[0], self.account_key or '',
                            self.route_generation)

    def _nc_require_destination(self):
        """The connection must still be the provider, environment and account this document was submitted to: another
        one would truthfully say that it does not know the document."""
        provider = self.provider_id
        if self.environment and self.environment != provider._nc_environment():
            raise contract.AdapterError(
                contract.ErrorCategory.CONFIGURATION, 'environment-changed',
                'the document was submitted to %s; the provider is now set to another' % self.environment)
        try:
            bound = self._nc_bound_route()
            # a renamed database may still ASK about its own documents; it sends nothing (_nc_require_route)
            policy.authorize_read(bound, replace(provider._nc_policy_route(self.route_generation),
                                                 tenant=bound.tenant))
        except policy.Blocked:
            raise contract.AdapterError(
                contract.ErrorCategory.CONFIGURATION, 'account-changed',
                'the connection no longer speaks for the account this document was submitted with') from None

    def _nc_require_route(self, active):
        """The last word before a document leaves. ``active`` is the route in use, locked by this transaction."""
        sends = self.env['ncollection.einvoice.submission.send']
        try:
            policy.authorize_send(
                self._nc_bound_route(), self.provider_id._nc_policy_route(self.route_generation), active,
                state=sends._nc_attempt_state(self), enabled=self.provider_id._nc_ready())
        except policy.Blocked as exc:
            raise contract.AdapterError(
                contract.ErrorCategory.CONFIGURATION, exc.code,
                'not sent: the connection it was queued for is not the one in use') from None

    def _nc_reconcile(self, adapter, request, since, sends):
        """An earlier send has no known outcome: ask the provider, never send blind. Returns the recovered result, a
        TRANSIENT 'outcome-unknown' while it is too early to trust an absence, or None when the provider provably does
        not hold the document (its open intents are cleared and it may be sent)."""
        self.ensure_one()
        found = adapter.find_submission(request)
        if found is None and 'proof_of_absence' not in adapter.CAPABILITIES:
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'absence-unproven',
                                        'this provider cannot prove that it does not hold a document')
        if found is not None:
            self.einvoice_id._log('reconciled', 'the ASP already holds the document: %s' % found.asp_document_id)
            return found
        now, ready_at = fields.Datetime.now(), since + RECONCILE_GRACE
        if not self.absence_checked_at or now - self.absence_checked_at >= ABSENCE_SPACING:
            self.write({'absence_checks': self.absence_checks + 1, 'absence_checked_at': now})
        if self.absence_checks < ABSENCE_CHECKS:
            ready_at = max(ready_at, self.absence_checked_at + ABSENCE_SPACING)
        if now < ready_at:
            return contract.SubmissionResult(
                status='failed', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
                error=contract.AdapterError(
                    contract.ErrorCategory.TRANSIENT, 'outcome-unknown',
                    'the ASP does not show the document yet; it is asked again before anything is sent',
                    retry_after=int((ready_at - now).total_seconds()) + 1))
        self.write({'absence_checks': 0, 'absence_checked_at': False})
        sends._nc_clear(self, 'absent')
        self.einvoice_id._log('reconciled', 'the ASP does not hold the document; it is sent again')
        return None

    def _nc_apply_result(self, result, number, reconciling=False):
        sub, einvoice = self, self.einvoice_id
        error = result.error
        attempt = {'submission_id': sub.id, 'number': number, 'response_sha256': result.response_sha256,
                   'error_category': error and error.category.value,
                   'error_code': error and _safe_text(error.code, 64),
                   'http_status': error and error.http_status}
        common = {'lease_until': False, 'error_category': attempt['error_category'],
                  'error_code': attempt['error_code'], 'error_message': error and _safe_text(error.message),
                  'http_status': attempt['http_status']}
        if result.correlation_id != sub.correlation_id or result.idempotency_key != sub.idempotency_key:
            error = contract.AdapterError(contract.ErrorCategory.PERMANENT, 'correlation-mismatch',
                                          'the provider answered for another submission')
            result = contract.SubmissionResult(status='failed', correlation_id=sub.correlation_id,
                                               idempotency_key=sub.idempotency_key, error=error)
            common.update(error_category='permanent', error_code='correlation-mismatch',
                          error_message=error.message)
            attempt.update(error_category='permanent', error_code='correlation-mismatch')
        elif result.status == 'accepted' and not result.asp_document_id:
            # it says it has the document but not which one: nothing can be followed, and nothing may be sent again
            error = contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'accepted-without-id',
                                          'the provider accepted the document but returned no id')
            result = contract.SubmissionResult(status='failed', correlation_id=sub.correlation_id,
                                               idempotency_key=sub.idempotency_key, error=error)
            common.update(error_category='transient', error_code=error.code, error_message=error.message)
            attempt.update(error_category='transient', error_code=error.code)
        # a failed LOOKUP (even refused credentials) says nothing about the earlier send: it stays unknown
        unknown = result.status == 'failed' and (reconciling or result.outcome_unknown)
        common['outcome_unknown'] = unknown
        if not unknown and result.status != 'accepted':
            # the provider provably holds nothing of this submission: the intent is closed
            self.env['ncollection.einvoice.submission.send']._nc_clear(sub, error.code if error else result.status)
        if result.status == 'accepted' and result.asp_document_id:
            self.env['ncollection.einvoice.submission.attempt'].create({**attempt, 'outcome': 'accepted'})
            sub.write({**common, 'state': 'done', 'asp_document_id': result.asp_document_id,
                       'next_poll_at': fields.Datetime.now() + timedelta(minutes=1),
                       'received_at': result.received_at, 'duplicate_seen': result.duplicate})
            einvoice.write({'asp_reference': result.asp_document_id})
            einvoice._transition('submission_state', 'submitted', 'asp_received',
                                 'document %s%s' % (result.asp_document_id, ' (duplicate send)' if result.duplicate
                                                    else ''), response_digest=result.response_sha256)
            einvoice._transition('submission_state', 'asp_accepted', 'asp_accepted', result.asp_document_id)
            self.env['ncollection.einvoice.event']._nc_reapply_pending(einvoice)
            return 'accepted'
        if result.status == 'rejected':
            self.env['ncollection.einvoice.submission.attempt'].create({**attempt, 'outcome': 'rejected'})
            sub.write({**common, 'state': 'rejected'})
            einvoice._nc_store_findings('asp', [self._nc_issue(error)])
            einvoice._transition('submission_state', 'asp_rejected', 'asp_rejected',
                                 error and str(error) or 'rejected', response_digest=result.response_sha256)
            return 'rejected'
        category = error.category if error else contract.ErrorCategory.PERMANENT
        if error and error.code == 'rate-limited' and result.not_stored:
            # our own pace held it back: nobody was asked, so it does not count towards giving up
            sub.restarted_at_attempt += 1
        tries = max(1, number - sub.restarted_at_attempt)
        if category == contract.ErrorCategory.TRANSIENT and not backoff.exhausted(tries):
            retry_at = fields.Datetime.now() + timedelta(
                seconds=backoff.delay(tries, sub.idempotency_key, error.retry_after))
            self.env['ncollection.einvoice.submission.attempt'].create(
                {**attempt, 'outcome': 'transient', 'retry_at': retry_at})
            sub.write({**common, 'state': 'retry_wait', 'next_attempt_at': retry_at})
            einvoice._transition('submission_state', 'transient_failure', 'transient_failure',
                                 '%s; retry at %s' % (error, retry_at))
            sub._nc_enqueue()
            return 'retry'
        if unknown or category in (contract.ErrorCategory.AUTHENTICATION, contract.ErrorCategory.CONFIGURATION):
            # an unknown outcome is never 'failed': the document may exist at the ASP, so a person decides
            self.env['ncollection.einvoice.submission.attempt'].create({**attempt, 'outcome': 'attention'})
            sub.write({**common, 'state': 'attention', 'next_attempt_at': False})
            einvoice._transition('submission_state', 'transient_failure', 'needs_administrator', str(error))
            return 'attention'
        self.env['ncollection.einvoice.submission.attempt'].create({**attempt, 'outcome': 'dead'})
        sub.write({**common, 'state': 'dead', 'next_attempt_at': False})
        if einvoice.submission_state == 'submitting':
            einvoice._transition('submission_state', 'permanent_failure', 'permanent_failure', str(error))
        else:
            einvoice._transition('submission_state', 'transient_failure', 'transient_failure', str(error))
            einvoice._transition('submission_state', 'permanent_failure', 'retries_exhausted', str(error))
        return 'dead'

    def _nc_issue(self, error):
        # the provider's own code is DATA in the finding, never a rule id: only OFFICIAL / NCOLLECTION rules exist
        return issues.make(
            'NCOLLECTION:asp_rejected', _safe_text(error.code if error else 'rejected', 64),
            "The ASP refused the document (%(code)s): %(message)s",
            {'code': _safe_text(error.code if error else 'rejected', 64),
             'message': _safe_text(error.message if error else '')})

    def _nc_job_poll(self):
        self.ensure_one()
        sub = self.sudo()
        if not sub.asp_document_id:
            return 'not acknowledged'
        now = fields.Datetime.now()
        age = now - (sub.last_attempt_at or sub.create_date or now)  # the last attempt is the one that was accepted
        health = self.env['ncollection.einvoice.health']
        held = health._nc_held_until(sub.provider_id)
        if held:
            sub.next_poll_at = held
            return 'held'
        interval = sub.provider_id._nc_status_interval(age, sub.idempotency_key)
        sub.write({'last_polled_at': now, 'next_poll_at': now + interval if interval else False})
        try:
            sub._nc_require_destination()
            status = sub.einvoice_id._nc_adapter(sub.provider_id).fetch_status(sub.asp_document_id,
                                                                               sub.correlation_id)
        except contract.AdapterError as exc:
            sub.einvoice_id._log('status_poll_failed', str(exc))
            health._nc_note(sub.provider_id, exc)
            failures = sub.poll_failures + 1
            if interval or not backoff.exhausted(failures):  # the last read of the schedule is not lost to one failure
                sub.next_poll_at = now + max(interval or timedelta(0), timedelta(
                    seconds=backoff.delay(failures, sub.idempotency_key, exc.retry_after)))
            sub.poll_failures = failures
            return 'poll failed'
        health._nc_note(sub.provider_id)
        sub.write({'last_synced_at': now, 'poll_failures': 0, 'awaiting_send': status.awaiting_send,
                   'provider_status': status.provider_status and _safe_text(status.provider_status, 64),
                   'provider_ended': status.settled and any(
                       (event.metadata or {}).get('needs_review') for event in status.events)})
        self.env['ncollection.einvoice.event']._nc_ingest(sub.provider_id, list(status.events), 'poll')
        sub.einvoice_id._nc_archive_artifacts(status.artifacts)
        if not status.incomplete and (status.settled or not sub.einvoice_id._nc_awaits_provider()):
            sub.write({'next_poll_at': False})
        elif status.retry_after and sub.next_poll_at:
            sub.next_poll_at = max(sub.next_poll_at, now + timedelta(seconds=status.retry_after))
        return 'polled'


class EInvoiceEventEngine(models.Model):
    _inherit = 'ncollection.einvoice.event'

    @api.model
    def _nc_ingest(self, provider, events, source):
        """Store each event once and apply what can be applied. Returns the stored records (duplicates excluded)."""
        stored = self.browse()
        for event in events:
            if not isinstance(event, contract.CallbackEvent) or not event.message_id:
                continue
            if event.kind == 'trigger':
                self.env['ncollection.einvoice.webhook']._nc_receive(provider, event)
                continue
            Event = self.sudo()
            if Event.search_count([('provider_id', '=', provider.id), ('message_id', '=', event.message_id)]):
                continue  # a duplicate delivery: already recorded, nothing changes
            if event.kind == 'inbound':
                stored |= self._nc_ingest_inbound(provider, event, source)
                continue
            einvoice = self._nc_match(provider, event)
            try:
                with self.env.cr.savepoint():
                    record = Event.create({
                        'provider_id': provider.id, 'source': source, 'message_id': _safe_text(event.message_id, 200),
                        'kind': _safe_text(event.kind, 32), 'status': _safe_text(event.status, 64),
                        'correlation_id': event.correlation_id, 'asp_document_id': event.asp_document_id,
                        'occurred_at': event.occurred_at, 'payload_sha256': event.payload_sha256,
                        'metadata_json': json.dumps(event.metadata or {}, sort_keys=True, default=str)[:20000],
                        'einvoice_id': einvoice.id or False, 'state': 'pending' if einvoice else 'orphan',
                        'note': False if einvoice else 'no e-invoice of this provider has this id',
                    })
            except psycopg2.errors.UniqueViolation:
                continue  # a concurrent delivery of the same event won the race
            stored |= record
            if einvoice:
                record._nc_apply()
                self._nc_reapply_pending(einvoice)
        return stored

    @api.model
    def _nc_trigger(self, provider, event):
        """Something happened to a document: read it from the provider in a job. A trigger is not evidence and
        may concern a document of somebody else, so its id is never written to the log; a lost one is made good by the
        polls. Returns what was done with it, for the webhook log."""
        if event.status == 'participant':
            provider._nc_participant_changed()
            return 'queued'
        if not event.asp_document_id:
            return 'unmatched'
        if event.status == 'inbound':
            self.env['ncollection.einvoice.inbound']._nc_enqueue_fetch(provider, event.asp_document_id)
            return 'queued'
        submission = self.env['ncollection.einvoice.submission'].sudo().search(
            [('provider_id', '=', provider.id), ('asp_document_id', '=', event.asp_document_id)], limit=1)
        submission._nc_enqueue_poll()
        return 'queued' if submission else 'unmatched'

    @api.model
    def _nc_ingest_inbound(self, provider, event, source):
        """An announcement that the ASP received a document for this Person: record it, enqueue the fetch. The
        document itself is fetched by the job (it waits on the provider), deduplicated there by its provider id."""
        if not event.asp_document_id:
            return self.browse()
        try:
            with self.env.cr.savepoint():
                record = self.sudo().create({
                    'provider_id': provider.id, 'source': source, 'message_id': _safe_text(event.message_id, 200),
                    'kind': 'inbound', 'status': _safe_text(event.status, 64),
                    'asp_document_id': event.asp_document_id,
                    'occurred_at': event.occurred_at, 'payload_sha256': event.payload_sha256, 'state': 'applied',
                    'applied_at': fields.Datetime.now(), 'note': 'inbound document announced; fetch queued'})
        except psycopg2.errors.UniqueViolation:
            return self.browse()
        self.env['ncollection.einvoice.inbound']._nc_enqueue_fetch(provider, event.asp_document_id)
        return record

    @api.model
    def _nc_match(self, provider, event):
        Sub = self.env['ncollection.einvoice.submission'].sudo()
        domain = [('provider_id', '=', provider.id)]
        sub = Sub.browse()
        if event.correlation_id:
            sub = Sub.search(domain + [('correlation_id', '=', event.correlation_id)], limit=1)
        if not sub and event.asp_document_id:
            sub = Sub.search(domain + [('asp_document_id', '=', event.asp_document_id)], limit=1)
        if sub and event.asp_document_id and sub.asp_document_id and sub.asp_document_id != event.asp_document_id:
            return self.env['ncollection.einvoice']  # ids disagree: never guess which document it is about
        return sub.einvoice_id

    def _nc_references(self):
        meta = json.loads(self.metadata_json or '{}')
        return {field: _safe_text(str(meta[key]), 200) for key, field in REFERENCE_KEYS.items() if meta.get(key)}

    def _nc_apply(self):
        """Apply ONE pending event. Returns True when it changed state or settled (applied/ignored)."""
        self.ensure_one()
        event = self.sudo()
        einvoice = event.einvoice_id
        target = EVENT_MAP.get((event.kind, event.status))
        if not target:
            event.write({'state': 'ignored', 'note': 'unknown event kind or status'})
            code = json.loads(event.metadata_json or '{}').get('needs_review')
            if code:
                # the provider says something about the document whose meaning its documentation leaves open. No state
                # is guessed from it; a person reads it (alert 'provider_review')
                einvoice.submission_ids.filtered(
                    lambda sub: sub.provider_id == event.provider_id and sub.state == 'done')[:1].write(
                        {'review_code': _safe_text(str(code), 64)})
                einvoice._log('provider_review', _safe_text(str(code), 64))
            return True
        dimension, new_state = target
        if new_state == 'tdd_available' and einvoice.fta_state in ('reported', 'report_failed'):
            # the FTA's answer was read first (or the provider prepared a new one after a refusal): keep which it is
            einvoice.write(event._nc_references())
            event.write({'state': 'applied', 'applied_at': fields.Datetime.now(), 'note': 'the FTA answer came first'})
            return True
        if dimension in NEEDS_ACCEPTED and einvoice.submission_state != 'asp_accepted':
            if einvoice.submission_state in ('asp_rejected', 'permanent_failure'):
                event.write({'state': 'ignored', 'note': 'the ASP did not accept the document'})
                return True
            return False  # wait: the ASP's acceptance has not been recorded yet
        current = einvoice[dimension]
        if current == new_state:
            event.write({'state': 'applied', 'applied_at': fields.Datetime.now(), 'note': 'already in this state'})
            return True
        if dimension == 'submission_state' and current in ('not_submitted', 'queued', 'submitting'):
            return False  # the send is still in flight: decide after its answer
        from .einvoice import TRANSITIONS
        allowed = TRANSITIONS[dimension].get(current, set())
        if new_state not in allowed:
            if not allowed:
                event.write({'state': 'ignored', 'note': 'conflicts with the final state %s' % current})
                return True
            return False
        einvoice._transition(dimension, new_state, '%s_%s' % (event.kind, event.status),
                             'event %s' % event.message_id, response_digest=event.payload_sha256)
        einvoice.write(event._nc_references())
        event.write({'state': 'applied', 'applied_at': fields.Datetime.now()})
        return True

    @api.model
    def _nc_reapply_pending(self, einvoice):
        """Apply waiting events until no more progress: events that arrived out of order settle in order."""
        for _round in range(10):
            pending = self.sudo().search([('einvoice_id', '=', einvoice.id), ('state', '=', 'pending')], order='id')
            progressed = False
            for event in pending:
                progressed |= event._nc_apply()
            if not progressed:
                break
