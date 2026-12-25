# -*- coding: utf-8 -*-
"""The prepared UAE e-invoice: one record per issued document revision, with five ORTHOGONAL states, an append-only
history
and an immutable archive.

IDENTITY IS NEVER SHARED. Nine different identifiers live in nine different fields and no field stands in for another:
Odoo's invoice number (``move_id.name``), this record's own id (``name``), the PINT invoice number snapshot
(``invoice_number``), the UUID, the seller TIN, the endpoint, the participant id registered by the ASP, the ASP /
exchange references and the FTA reference. The XML builder reads only snapshot fields; network identifiers are written
only by an adapter's result, never by this engine.

STATES ARE NOT "SENT". ``local_state`` (our own checks and the official validation), ``submission_state`` (what the ASP
has done), ``exchange_state`` (the buyer's ASP), ``fta_state`` (tax-authority reporting) and ``business_state`` are
separate and move independently; a document that validated locally says nothing about delivery.

IMMUTABILITY. Once a document leaves ``not_submitted`` it is ``locked``: its snapshot, its identity and its XML can no
longer change; corrections are a credit note or a new invoice (MD 243 Art 6(2)), never an edit. A document the ASP or
the
receiving side REFUSED is corrected by a new revision with its own UUID (models/correction.py); the refused one stays
as it was sent. The history is
append-only, the XML attachments cannot be modified or deleted, and the record itself is never deleted.
"""

import json
import uuid as uuid_lib

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain

from ..lib import codelists
from ..lib.identity import FLAG_ORDER, transaction_type_code
from .guards import without_unsafe_defaults

LOCAL_STATES = [
    ('not_required', 'Not required'),
    ('draft', 'Draft'),
    ('ready', 'Ready'),
    ('locally_checked', 'Locally checked'),
    ('validated', 'Validated'),
    ('validation_failed', 'Validation failed'),
]
SUBMISSION_STATES = [
    ('not_submitted', 'Not submitted'),
    ('queued', 'Queued'),
    ('submitting', 'Submitting'),
    ('submitted', 'Submitted'),
    ('asp_accepted', 'ASP accepted'),
    ('asp_rejected', 'ASP rejected'),
    ('transient_failure', 'Failed (will retry)'),
    ('permanent_failure', 'Failed (permanent)'),
]
EXCHANGE_STATES = [
    ('pending', 'Pending'),
    ('retrying', 'Delivery failed, the ASP is retrying'),
    ('delivered', 'Delivered'),
    ('rejected_by_buyer_asp', 'Rejected by buyer ASP'),
    ('report_only', 'Not exchanged (no buyer on the network)'),
]
FTA_STATES = [
    ('pending', 'Pending'),
    # the ASP generated the Tax Data Document; whether the FTA received and accepted it is NOT known from that
    ('tdd_available', 'Tax data prepared by the ASP'),
    # the FTA's answer as the ASP states it, only where its contract defines a field for exactly that
    ('reported', 'Accepted by the FTA (stated by the ASP)'),
    ('report_failed', 'Not accepted by the FTA (stated by the ASP)'),
    ('not_applicable', 'Not applicable'),
]
# Peppol Message Level Status of the transmission (AB / AP / RE): about the MESSAGE, never the invoice's business state
MLS_STATES = [
    ('pending', 'Pending'),
    ('acknowledged', 'Acknowledged'),
    ('accepted', 'Accepted'),
    ('rejected', 'Rejected'),
    ('not_applicable', 'Not applicable'),
]
# the buyer's Invoice Response (Peppol UNCL4343 subset): the business answer, distinct from transport and tax states
BUSINESS_STATES = [
    ('unknown', 'Unknown'),
    ('acknowledged', 'Acknowledged by the buyer'),
    ('in_process', 'In process'),
    ('under_query', 'Under query'),
    ('conditionally_accepted', 'Conditionally accepted'),
    ('accepted', 'Accepted by the buyer'),
    ('rejected', 'Rejected by the buyer'),
    ('paid', 'Paid'),
]
_OPEN_BUSINESS = {'unknown', 'acknowledged', 'in_process', 'under_query', 'conditionally_accepted', 'accepted'}

# the legal moves of each dimension. Anything else is refused: no state can be skipped or revived by accident.
TRANSITIONS = {
    'local_state': {
        # not_required: the scope classifier (lib/scope.py) found no e-invoice obligation; preparing again re-decides
        'not_required': {'draft'},
        'draft': {'ready', 'not_required'},
        'ready': {'draft', 'locally_checked'},
        'locally_checked': {'draft', 'ready', 'validated', 'validation_failed'},
        'validation_failed': {'draft', 'ready', 'locally_checked'},
        'validated': {'draft'},
    },
    'submission_state': {
        'not_submitted': {'queued'},
        # back to not_submitted: only what provably never left, taken back by an activation administrator
        'queued': {'submitting', 'permanent_failure', 'not_submitted'},
        'submitting': {'submitted', 'transient_failure', 'permanent_failure', 'asp_rejected'},
        'submitted': {'asp_accepted', 'asp_rejected', 'transient_failure'},
        'transient_failure': {'queued', 'permanent_failure', 'not_submitted'},
        'asp_accepted': set(),
        'asp_rejected': set(),
        # only a manager's explicit restart of a document the ASP provably never stored
        'permanent_failure': {'queued', 'not_submitted'},
    },
    'exchange_state': {
        'pending': {'retrying', 'delivered', 'rejected_by_buyer_asp', 'report_only'},
        'retrying': {'delivered', 'rejected_by_buyer_asp', 'report_only'},
        'delivered': set(),
        'rejected_by_buyer_asp': set(),
        'report_only': set(),
    },
    'fta_state': {
        'pending': {'tdd_available', 'reported', 'report_failed', 'not_applicable'},
        'tdd_available': {'reported', 'report_failed'},
        'report_failed': {'reported'},
        'reported': set(),
        'not_applicable': set(),
    },
    'mls_state': {
        'pending': {'acknowledged', 'accepted', 'rejected', 'not_applicable'},
        'acknowledged': {'accepted', 'rejected'},
        'accepted': set(),
        'rejected': set(),
        'not_applicable': set(),
    },
    # a buyer may move between the open answers; rejected and paid are final
    'business_state': {
        state: (_OPEN_BUSINESS | {'rejected', 'paid'}) - {state, 'unknown'} for state in _OPEN_BUSINESS
    } | {'rejected': set(), 'paid': set()},
}

# what an e-invoicing USER may type. Every other field is written only by the engine, which runs as ``sudo()`` (the
# engine channel). The channel is ``env.su`` and nothing the client can send: an earlier draft keyed it on a context
# flag, which any RPC caller could set (security review, 2026-10-22).
USER_FIELDS = {'flag_' + name for name in FLAG_ORDER} | {
    'buyer_not_onboarded',
    'billing_frequency',
    'invoice_note',
    'period_start',
    'period_end',
    'beneficiary_id',
    'principal_id',
    'credit_reason',
    'payment_means_override',
    'advance_move_ids',
}
# a manager's: they move the retention date of a record, so they are restricted and always logged
RETENTION_FIELDS = {'retention_class', 'retention_anchor_date'}
# a manager's too: declaring an MD 243 Art 4 exclusion removes the e-invoice obligation, so it is restricted and logged
EXCLUSION_FIELDS = {'excluded_transaction'}
MANAGER_FIELDS = RETENTION_FIELDS | EXCLUSION_FIELDS
MANAGER_GROUP = 'ncollection_uae_einvoicing.group_einvoice_manager'
UAE_TZ = 'Asia/Dubai'
LICENCE_MODULE = 'ncollection_uae_einvoicing'

# fields that describe the document and its identity: frozen once the document is locked
LOCKED_FIELDS = (
    USER_FIELDS
    | {
        'move_id',
        'revision',
        'document_kind',
        'self_billing',
        'self_billing_agreement_id',
        'type_code',
        'spec_version',
        'customization_id',
        'profile_id',
        'uuid',
        'invoice_number',
        'payload_json',
        'xml_attachment_id',
        'xml_sha256',
        'seller_tin',
        'seller_trn',
        'seller_endpoint_scheme',
        'seller_endpoint_id',
        'buyer_tin',
        'buyer_trn',
        'buyer_endpoint_scheme',
        'buyer_endpoint_id',
        'buyer_endpoint_source',
        'payment_means_code',
        'credit_reason',
        'vat_point_date',
        'reconciliation_state',
        'reconciliation_json',
        'company_id',
        'excluded_transaction',
        'scope_state',
        'scope_reason_code',
        'scope_reason',
        'scope_source',
        'scope_window',
        'transaction_date',
        'issue_deadline',
        'vat_issue_deadline',
    }
    | {'flag_' + name for name in FLAG_ORDER}
)
# fields only an adapter result / the state machine may write
STATE_FIELDS = {'local_state', 'submission_state', 'exchange_state', 'fta_state', 'mls_state', 'business_state',
                'locked'}
NETWORK_FIELDS = {'asp_participant_id', 'asp_reference', 'exchange_reference', 'fta_reference', 'tdd_reference',
                  'tdd_attachment_id'}


class EInvoice(models.Model):
    _name = 'ncollection.einvoice'
    _description = 'UAE e-invoice'
    _order = 'id desc'

    name = fields.Char(string='E-invoice record', readonly=True, copy=False, default='/', index=True)
    company_id = fields.Many2one('res.company', required=True, index=True, default=lambda self: self.env.company)
    move_id = fields.Many2one(
        'account.move',
        string='Accounting document',
        required=True,
        ondelete='restrict',
        index=True,
        domain="[('move_type', 'in', ('out_invoice', 'out_refund', 'in_invoice', 'in_refund')), "
        "('state', '=', 'posted')]",
    )
    # a vendor bill / vendor refund is e-invoiced ONLY as a self-billed document (PINT AE Self-Billing, 389 / 261):
    # this company, the buyer, issues it for the supplier under a self-billing agreement (Guidelines V2.1 §10.3)
    self_billing = fields.Boolean(string='Self-billed', readonly=True, copy=False)
    self_billing_agreement_id = fields.Many2one(
        'ncollection.einvoice.self.billing.agreement',
        string='Self-billing agreement',
        readonly=True,
        copy=False,
        ondelete='restrict',
        help="The agreement with the supplier under which this company issued the document (decided at preparation).",
    )
    revision = fields.Integer(default=1, readonly=True)
    supersedes_id = fields.Many2one(
        'ncollection.einvoice',
        string='Corrects',
        readonly=True,
        copy=False,
        ondelete='restrict',
        index=True,
        help="The refused e-invoice this one replaces. It keeps its XML, its findings and its history unchanged.",
    )
    superseded_by_id = fields.Many2one(
        'ncollection.einvoice', string='Corrected by', readonly=True, copy=False, ondelete='restrict'
    )
    needs_correction = fields.Boolean(
        compute='_compute_needs_correction',
        help="The document was refused and nothing has replaced it yet: correct the data and submit it again.",
    )
    document_kind = fields.Selection([('invoice', 'Invoice'), ('credit_note', 'Credit note')], required=True,
                                     string='Document type')
    direction = fields.Selection([('outbound', 'Outbound')], default='outbound', required=True)  # 'inbound' reserved
    type_code = fields.Char(string='Type code', readonly=True)
    spec_version = fields.Char(string='PINT-AE release', readonly=True)
    customization_id = fields.Char(readonly=True)
    profile_id = fields.Char(readonly=True)

    # --- identity (nine separate fields: see the module docstring)
    uuid = fields.Char(string='UUID', readonly=True, copy=False, index=True)
    invoice_number = fields.Char(string='Invoice number (PINT BT-001 snapshot)', readonly=True)
    seller_tin = fields.Char(string='Seller TIN', readonly=True)
    seller_trn = fields.Char(string='Seller TRN', readonly=True)
    seller_endpoint_scheme = fields.Char(string='Seller endpoint scheme', readonly=True)
    seller_endpoint_id = fields.Char(string='Seller endpoint', readonly=True)
    buyer_tin = fields.Char(string='Buyer TIN', readonly=True)
    buyer_trn = fields.Char(string='Buyer TRN', readonly=True)
    buyer_endpoint_scheme = fields.Char(string='Buyer endpoint scheme', readonly=True)
    buyer_endpoint_id = fields.Char(string='Buyer endpoint', readonly=True)
    buyer_endpoint_source = fields.Char(string='Buyer endpoint taken from', readonly=True)
    asp_participant_id = fields.Char(string='Participant ID (ASP)', readonly=True, copy=False)
    asp_reference = fields.Char(string='Provider document ID', readonly=True, copy=False)
    exchange_reference = fields.Char(readonly=True, copy=False)
    fta_reference = fields.Char(string='FTA reference', readonly=True, copy=False)
    tdd_reference = fields.Char(
        string='Tax Data Document',
        readonly=True,
        copy=False,
        help="Digest of the Tax Data Document the ASP generated. It is not a confirmation by the FTA.",
    )
    tdd_attachment_id = fields.Many2one(
        'ir.attachment', string='Tax Data Document (XML)', readonly=True, copy=False, ondelete='restrict',
        help="The Tax Data Document exactly as the ASP gave it. It is not a confirmation by the FTA.")

    # --- per-document PINT data (editable until the document is locked)
    flag_free_zone = fields.Boolean(string='Free zone')
    flag_deemed_supply = fields.Boolean(string='Deemed supply')
    flag_margin_scheme = fields.Boolean(string='Margin scheme')
    flag_summary = fields.Boolean(string='Summary invoice')
    flag_continuous_supply = fields.Boolean(string='Continuous supply')
    flag_agent_billing = fields.Boolean(string='Billing by an agent')
    flag_ecommerce = fields.Boolean(string='E-commerce')
    flag_export = fields.Boolean(string='Export')
    transaction_type_code = fields.Char(compute='_compute_transaction_type_code', store=True)
    buyer_not_onboarded = fields.Boolean(
        help="The buyer is known NOT to be on UAE e-invoicing. Only then is the predefined 'not onboarded' endpoint "
        "used; "
        "a missing TIN is never taken to mean this."
    )
    billing_frequency = fields.Selection(
        lambda self: [(c, r.get('name', c)) for c, r in sorted(codelists.load('billing_frequency').rows.items())]
    )
    invoice_note = fields.Char(
        string='Invoice note',
        help="Free text printed on the e-invoice (IBT-022). Required when the billing frequency is 'Others'.",
    )
    period_start = fields.Date()
    period_end = fields.Date()
    beneficiary_id = fields.Char()
    principal_id = fields.Char()
    credit_reason = fields.Selection(
        lambda self: [(c, r.get('name', c)) for c, r in sorted(codelists.load('credit_reason').rows.items())]
    )
    payment_means_override = fields.Char(help="Overrides the payment-method map for this document (an official code).")
    advance_move_ids = fields.Many2many(
        'account.move',
        'ncollection_einvoice_advance_rel',
        'einvoice_id',
        'move_id',
        string='Advance invoices',
        help="The tax invoices already issued for advance payments of this supply. The final invoice references them "
        "(IBT-025 / IBT-026) and covers only the remaining balance (UAE Electronic Invoicing Guidelines V2.1 App 5 "
        "§17.1).",
    )

    # --- scope (lib/scope.py): is an e-invoice required at all? Decided by the engine at every preparation.
    excluded_transaction = fields.Selection(
        [
            ('sovereign', "Government sovereign activity (MD 243 Art 4(1)(a))"),
            ('airline_passenger', "Airline passenger transport with an e-ticket (MD 243 Art 4(1)(b))"),
            ('airline_ancillary', "Airline ancillary service with an EMD (MD 243 Art 4(1)(c))"),
            ('airline_cargo', "Airline cargo with an air waybill, first 24 months (MD 243 Art 4(1)(d))"),
            ('financial_services', "Exempt or zero-rated financial services (MD 243 Art 4(1)(e))"),
        ],
        string='Declared exclusion',
        help="Declared by an e-invoicing manager and verified by the engine as far as the data allows. A declaration "
        "the engine cannot accept is reported and the document stays in scope.",
    )
    transaction_date = fields.Date(
        string='Date of business transaction',
        readonly=True,
        help="The VAT point date when the document has one, else the invoice date.",
    )
    scope_state = fields.Selection(
        [('in_scope', 'E-invoice required'), ('not_required', 'Not required')], readonly=True, copy=False
    )
    scope_reason_code = fields.Char(readonly=True, copy=False)
    scope_reason = fields.Char(readonly=True, copy=False)
    scope_source = fields.Char(string='Scope source', readonly=True, copy=False)
    scope_window = fields.Char(readonly=True, copy=False, help="The dated window the decision rests on, if any.")

    # --- issuance deadline (lib/business_days.py). Shown and listed; it does not change submission behaviour.
    issue_deadline = fields.Date(
        string='Issue deadline',
        readonly=True,
        copy=False,
        help="14 Business Days after the date of the business transaction (MD 243/2025 Art 6(5) as replaced by MD "
        "197/2026), counting the configured official holidays.",
    )
    vat_issue_deadline = fields.Date(
        string='VAT Law deadline',
        readonly=True,
        copy=False,
        help="The separate VAT-Law timeline for a Registrant (MD 243/2025 Art 6(4)); computed only when the period is "
        "configured (OCQ-23).",
    )
    is_overdue = fields.Boolean(
        string='Overdue',
        compute='_compute_is_overdue',
        search='_search_is_overdue',
        help="The issue deadline has passed (in the UAE time zone) and the e-invoice has not been submitted, or it "
        "was refused and not corrected.",
    )
    payment_means_code = fields.Char(readonly=True)
    vat_point_date = fields.Date(readonly=True)

    # --- artefacts
    payload_json = fields.Text(readonly=True)
    xml_attachment_id = fields.Many2one('ir.attachment', readonly=True, ondelete='restrict', string='XML file')
    xml_sha256 = fields.Char(string='XML checksum (SHA-256)', readonly=True)
    reconciliation_state = fields.Selection(
        [('exact', 'Exact'), ('within_tolerance', 'Within official tolerance'), ('blocked', 'Blocked')], readonly=True
    )
    reconciliation_json = fields.Text(readonly=True)

    # --- states
    local_state = fields.Selection(LOCAL_STATES, default='draft', required=True, readonly=True, index=True)
    submission_state = fields.Selection(SUBMISSION_STATES, default='not_submitted', required=True, readonly=True)
    exchange_state = fields.Selection(EXCHANGE_STATES, default='pending', required=True, readonly=True)
    fta_state = fields.Selection(FTA_STATES, default='pending', required=True, readonly=True)
    mls_state = fields.Selection(MLS_STATES, string='Message level status', default='pending', required=True,
                                 readonly=True)
    business_state = fields.Selection(BUSINESS_STATES, default='unknown', required=True, readonly=True)
    locked = fields.Boolean(readonly=True, copy=False)
    headline = fields.Char(compute='_compute_headline')
    # What the operator sees, in one word. The five preparation values never say "sent"; the rest speak only of what
    # the ASP really answered. Whether the FTA was told is NOT here: it has its own dimension (fta_state).
    ui_status = fields.Selection(
        [
            ('not_required', 'Not required'),
            ('draft', 'Draft'),
            ('ready', 'Ready'),
            ('invalid', 'Invalid'),
            ('validated', 'Validated'),
            ('sending', 'Sending'),
            ('attention', 'Needs attention'),
            ('submitted', 'Submitted'),
            ('accepted', 'Accepted'),
            ('rejected', 'Rejected'),
            ('not_sent', 'Not sent'),
            ('superseded', 'Corrected'),
        ],
        string='Status',
        compute='_compute_ui_status',
        help="Not required: no e-invoice obligation (see Scope). Draft: not prepared yet. Invalid: blocking findings "
        "or failed official validation. Ready: prepared (and possibly turned into XML), not yet officially "
        "validated. Validated: the official PINT-AE rules passed, nothing has been transmitted. Sending: waiting to "
        "be sent, or the ASP has not confirmed yet that it holds it. Needs attention: it stopped and "
        "waits for a person. Submitted: the ASP holds it. Accepted: the "
        "receiving side answered positively, or the ASP accepted a document that is not exchanged with a buyer; what "
        "happened to the tax data is a separate status. Rejected: the ASP or the receiving side refused it. Not sent: "
        "every attempt failed and the ASP does not hold it. Corrected: a newer e-invoice replaced it.",
    )

    line_ids = fields.One2many('ncollection.einvoice.line', 'einvoice_id')
    history_ids = fields.One2many('ncollection.einvoice.history', 'einvoice_id', readonly=True)
    validation_ids = fields.One2many('ncollection.einvoice.validation', 'einvoice_id', readonly=True)

    # --- retention (fail-closed: see retention.py)
    retention_class = fields.Selection(
        [
            ('unclassified', 'Not classified'),
            ('taxable_person', 'Taxable Person'),
            ('other_person', 'Other Person'),
            ('real_estate', 'Real estate record'),
        ],
        default='unclassified',
        required=True,
    )
    retention_anchor_date = fields.Date(
        help="The date the retention period runs from (e.g. the end of the Tax Period). "
        "Set by the accountant; never inferred."
    )
    retain_until = fields.Date(
        compute='_compute_retain_until',
        help="Empty means: NOT purgeable. Computed only from a " "confirmed retention rule and the legal holds.",
    )

    _move_revision_unique = models.Constraint(
        'unique(move_id, revision)', 'This document revision already has an e-invoice.'
    )
    _name_unique = models.Constraint('unique(name)', 'The e-invoice record number must be unique.')
    _uuid_unique = models.Constraint('unique(uuid)', 'The e-invoice UUID must be unique.')

    # ------------------------------------------------------------------ computed
    @api.depends(*['flag_' + name for name in FLAG_ORDER])
    def _compute_transaction_type_code(self):
        for record in self:
            record.transaction_type_code = transaction_type_code({name: record['flag_' + name] for name in FLAG_ORDER})

    @api.depends('local_state', 'submission_state', 'exchange_state', 'fta_state')
    def _compute_headline(self):
        labels = {
            'not_required': 'Not required',
            'draft': 'Draft',
            'ready': 'Ready',
            'locally_checked': 'Checked',
            'validated': 'Validated',
            'validation_failed': 'Validation failed',
        }
        for record in self:
            if record.submission_state == 'not_submitted':
                record.headline = labels[record.local_state]
            else:
                record.headline = dict(SUBMISSION_STATES)[record.submission_state]

    def _nc_is_refused(self):
        """The ASP, or the receiving side, refused this document, or it was provably never stored by the ASP."""
        self.ensure_one()
        return (
            self.submission_state == 'asp_rejected'
            # 'failed' alone is not a proof: an answer that was lost may hide a stored document
            or (self.submission_state == 'permanent_failure' and not self.sudo().current_submission_id.outcome_unknown)
            or self.mls_state == 'rejected'
            or self.exchange_state == 'rejected_by_buyer_asp'
        )

    @api.depends('submission_state', 'mls_state', 'exchange_state', 'superseded_by_id',
                 'submission_ids.outcome_unknown')
    def _compute_needs_correction(self):
        for record in self:
            record.needs_correction = not record.superseded_by_id and record._nc_is_refused()

    @api.depends('local_state', 'validation_ids.severity', 'submission_state', 'mls_state', 'exchange_state',
                 'superseded_by_id', 'submission_ids.outcome_unknown', 'submission_ids.state')
    def _compute_ui_status(self):
        for record in self:
            state = record.local_state
            if record.superseded_by_id:
                record.ui_status = 'superseded'
            elif record._nc_is_refused():
                record.ui_status = 'not_sent' if record.submission_state == 'permanent_failure' else 'rejected'
            elif record.mls_state == 'accepted' or record.exchange_state == 'report_only':
                record.ui_status = 'accepted'
            elif record.submission_state != 'not_submitted':
                held = record.submission_state in ('submitted', 'asp_accepted')
                waiting = record.submission_ids[:1].state == 'attention'  # nothing moves until a person acts
                record.ui_status = 'submitted' if held else 'attention' if waiting else 'sending'
            elif state == 'not_required':
                record.ui_status = 'not_required'
            elif state == 'validated':
                record.ui_status = 'validated'
            elif state == 'validation_failed':
                record.ui_status = 'invalid'
            elif state in ('ready', 'locally_checked'):
                record.ui_status = 'ready'
            elif any(v.severity == 'error' for v in record.validation_ids):
                record.ui_status = 'invalid'
            else:
                record.ui_status = 'draft'

    def _nc_today(self):
        """Today in the UAE (Asia/Dubai), whatever the server's or the user's time zone."""
        return fields.Date.context_today(self.with_context(tz=UAE_TZ))

    @api.depends(
        'issue_deadline', 'submission_state', 'local_state', 'mls_state', 'exchange_state', 'superseded_by_id',
        'move_id.state')
    def _compute_is_overdue(self):
        today = self._nc_today()
        for record in self:
            record.is_overdue = bool(
                record.issue_deadline
                and record.issue_deadline < today
                and (record.submission_state == 'not_submitted' or record.needs_correction)
                and record.local_state != 'not_required'
                and not record.superseded_by_id
                and record.move_id.state != 'cancel'
            )

    def _search_is_overdue(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise UserError(self.env._("Unsupported search on overdue."))
        overdue = Domain.AND([
            [('issue_deadline', '<', self._nc_today()), ('local_state', '!=', 'not_required'),
             ('superseded_by_id', '=', False), ('move_id.state', '!=', 'cancel')],
            Domain.OR([
                [('submission_state', 'in', ('not_submitted', 'asp_rejected', 'permanent_failure'))],
                [('mls_state', '=', 'rejected')],
                [('exchange_state', '=', 'rejected_by_buyer_asp')],
            ]),
        ])
        return overdue if (operator == '=') == value else ~overdue

    @api.depends('retention_class', 'retention_anchor_date', 'company_id')
    def _compute_retain_until(self):
        for record in self:
            record.retain_until = self.env['ncollection.einvoice.retention.rule']._retain_until_for(record)

    # ------------------------------------------------------------------ lifecycle guards
    def _nc_licensed(self):
        """True only when this tenant's licence NAMES the module. Fail-CLOSED, unlike the product's generic licence
        enforcement (which is fail-open for an empty list): a regulated capability that nobody licensed does not run.
        ``ncollection_core``'s Ring 2 never gates ``ncollection.*`` models by name, so this mirrors the licence at the
        ORM here (Standing Rule 4)."""
        config = self.env['ncollection.workspace.config'].sudo().get_config()
        return bool(config) and LICENCE_MODULE in config.get_allowed_module_list()

    def _nc_require_licence(self):
        if not self._nc_licensed():
            raise UserError(self.env._("UAE e-invoicing is not licensed for this workspace."))

    @api.model
    def _nc_switched_on(self, company):
        """The same two switches as ``_nc_require_usable``, for work nobody clicked: while the licence or the company's
        own switch is off, no job talks to the provider for a new document and nothing is booked. Only the status of
        what was already sent is still read: it is the evidence of a document that left."""
        return self._nc_licensed() and bool(self.env['ncollection.einvoice.config'].sudo().search_count(
            [('company_id', '=', company.id), ('enabled', '=', True)], limit=1))

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_require_licence()
        # a client-supplied ``default_<field>`` would fill state, identity or the archive link past the whitelist.
        # Under
        # sudo too: an engine method called by a user runs with that user's context, and the engine gives every value
        creator = without_unsafe_defaults(
            self, () if self.env.su else USER_FIELDS | MANAGER_FIELDS | {'move_id', 'company_id'})
        for vals in vals_list:
            if not self.env.su:
                # the engine, not the caller, supplies state, identity, snapshots, references and archive links
                engine = set(vals) - USER_FIELDS - MANAGER_FIELDS - {'move_id', 'company_id'}
                if engine:
                    raise UserError(
                        self.env._(
                            "These values are set by the e-invoicing engine and cannot be supplied: %s.",
                            ', '.join(sorted(engine)),
                        )
                    )
                if RETENTION_FIELDS & set(vals) and not self.env.user.has_group(MANAGER_GROUP):
                    raise AccessError(self.env._("Only an e-invoicing manager can set the retention class or anchor."))
                if EXCLUSION_FIELDS & set(vals) and not self.env.user.has_group(MANAGER_GROUP):
                    raise AccessError(self.env._("Only an e-invoicing manager can declare an excluded transaction."))
            move = self.env['account.move'].browse(vals.get('move_id'))
            if not move:
                raise UserError(self.env._("An e-invoice belongs to an accounting document."))
            if move.move_type not in ('out_invoice', 'out_refund', 'in_invoice', 'in_refund'):
                raise UserError(
                    self.env._("Only invoices, credit notes and self-billed vendor bills can be e-invoiced.")
                )
            self_billed = move.move_type in ('in_invoice', 'in_refund')
            if self_billed and move.nc_inbound_id:
                raise UserError(
                    self.env._(
                        "This vendor bill was created from an e-invoice the supplier sent: it is a received document "
                        "and cannot be self-billed again."
                    )
                )
            if self_billed and not self.env['ncollection.einvoice.self.billing.agreement'].sudo()._nc_for(
                move.company_id, move.commercial_partner_id, None
            )['any']:
                # a checkbox never makes a document self-billed: an agreement a manager activated must exist first
                raise UserError(
                    self.env._(
                        "A vendor bill is e-invoiced only as a self-billed document, and there is no active "
                        "self-billing agreement with %s. An e-invoicing manager must record the agreement first.",
                        move.commercial_partner_id.display_name,
                    )
                )
            vals['self_billing'] = self_billed
            if move.state != 'posted':
                raise UserError(self.env._("Only a posted document can be prepared as an e-invoice."))
            if vals.get('company_id') and vals['company_id'] != move.company_id.id:
                raise UserError(self.env._("The e-invoice company must be the company of the accounting document."))
            vals['company_id'] = move.company_id.id  # never the session's active company
            if vals.get('name', '/') == '/':
                vals['name'] = self.env['ir.sequence'].next_by_code('ncollection.einvoice') or '/'
            vals['document_kind'] = 'credit_note' if move.move_type in ('out_refund', 'in_refund') else 'invoice'
        records = super(EInvoice, creator).create(vals_list)
        records._log('created')
        for record in records.filtered('excluded_transaction'):
            record._log('exclusion_declared', record.excluded_transaction)
        return records

    def write(self, vals):
        keys = set(vals)
        self._nc_require_licence()
        if not self.env.su:
            allowed = USER_FIELDS | MANAGER_FIELDS | {'line_ids'}
            if self.env.user.has_group('ncollection_uae_einvoicing.group_einvoice_service'):
                allowed |= NETWORK_FIELDS
            engine = keys - allowed
            if engine & STATE_FIELDS:
                raise UserError(self.env._("States are changed only by the e-invoicing engine, not directly."))
            if engine & NETWORK_FIELDS:
                raise UserError(self.env._("Network references are written only by the provider adapter."))
            if engine:
                raise UserError(
                    self.env._(
                        "These fields are written only by the e-invoicing engine: %s.", ', '.join(sorted(engine))
                    )
                )
            if RETENTION_FIELDS & keys and not self.env.user.has_group(MANAGER_GROUP):
                raise AccessError(self.env._("Only an e-invoicing manager can set the retention class or anchor."))
            if EXCLUSION_FIELDS & keys and not self.env.user.has_group(MANAGER_GROUP):
                raise AccessError(self.env._("Only an e-invoicing manager can declare an excluded transaction."))
            editable = ('draft', 'ready', 'not_required')
            if (USER_FIELDS | EXCLUSION_FIELDS) & keys and any(r.local_state not in editable for r in self):
                raise UserError(
                    self.env._("This e-invoice has already been checked. Prepare it again before changing its data.")
                )
        before = (
            {record.id: (record.retention_class, record.retention_anchor_date) for record in self}
            if RETENTION_FIELDS & keys
            else {}
        )
        for record in self:
            if record.locked and LOCKED_FIELDS & keys:
                raise UserError(
                    self.env._(
                        "This e-invoice has been submitted and is locked: its content cannot change. Issue a credit "
                        "note or a new invoice instead, or use Correct and resubmit when it was refused."
                    )
                )
        result = super().write(vals)
        for record in self if EXCLUSION_FIELDS & keys else self.browse():
            record._log('exclusion_declared', record.excluded_transaction or 'cleared')
            if record.local_state == 'ready':
                # the earlier decision no longer holds: the document must be prepared (and its scope decided) again
                record._transition('local_state', 'draft', 'exclusion_changed')
        for record in self if RETENTION_FIELDS & keys else self.browse():
            old = before[record.id]
            record._log(
                'retention_changed',
                '%s / %s -> %s / %s' % (old + (record.retention_class, record.retention_anchor_date)),
            )
        return result

    @api.constrains('advance_move_ids', 'move_id')
    def _check_advance_invoices(self):
        """Guidelines V2.1 App 5 §17.1: the advance was invoiced BEFORE the final invoice, to the same customer, as a
        tax invoice. Anything else is refused at the ORM, whatever the client."""
        for record in self:
            move = record.move_id
            for advance in record.advance_move_ids:
                if move.move_type != 'out_invoice':
                    raise ValidationError(self.env._("Only an invoice can reference advance invoices."))
                if advance == move:
                    raise ValidationError(self.env._("An invoice cannot reference itself as its advance."))
                if (
                    advance.move_type != 'out_invoice'
                    or advance.state != 'posted'
                    or advance.company_id != move.company_id
                    or advance.commercial_partner_id != move.commercial_partner_id
                ):
                    raise ValidationError(
                        self.env._(
                            "%s is not a posted customer invoice of the same company and customer.",
                            advance.display_name,
                        )
                    )
                if advance.invoice_date and move.invoice_date and advance.invoice_date > move.invoice_date:
                    raise ValidationError(
                        self.env._("The advance invoice %s is dated after this invoice.", advance.display_name)
                    )

    @api.constrains('company_id', 'move_id')
    def _check_company_is_the_documents(self):
        for record in self:
            if record.move_id.company_id != record.company_id:
                raise ValidationError(
                    self.env._("The e-invoice company must be the company of the accounting document.")
                )

    @api.ondelete(at_uninstall=False)
    def _nc_never_delete(self):
        """An e-invoice record is NEVER deleted. From its first row of history it is part of the regulated archive; a
        mistaken draft is simply not prepared further. (The append-only history also references it with a restrict
        key.) Uninstalling the module is the only path that removes the tables, and that is an infrastructure act."""
        raise UserError(self.env._("E-invoice records are part of the regulated archive and are never deleted."))

    # ------------------------------------------------------------------ state machine
    def _transition(self, dimension, new_state, event, detail='', response_digest=None, attachment=None):
        """Move one state dimension along a legal edge and append the history row. Returns self."""
        for record in self:
            current = record[dimension]
            if new_state == current:
                continue
            if new_state not in TRANSITIONS[dimension].get(current, set()):
                raise UserError(
                    self.env._(
                        "Illegal e-invoice transition: %(dimension)s cannot go from %(old)s to %(new)s.",
                        dimension=dimension,
                        old=current,
                        new=new_state,
                    )
                )
            vals = {dimension: new_state}
            if dimension == 'submission_state' and current == 'not_submitted':
                if record.local_state != 'validated':
                    raise UserError(
                        self.env._("Only an officially validated e-invoice can leave the 'not submitted' state.")
                    )
                vals['locked'] = True
            record.sudo().write(vals)
            self.env['ncollection.einvoice.history'].sudo().create(
                {
                    'einvoice_id': record.id,
                    'dimension': dimension,
                    'from_state': current,
                    'to_state': new_state,
                    'event': event,
                    'detail': (detail or '')[:2000],
                    'response_digest': response_digest,
                    'attachment_id': attachment.id if attachment else False,
                }
            )
        return self

    def _log(self, event, detail='', attachment=None):
        for record in self:
            self.env['ncollection.einvoice.history'].sudo().create(
                {
                    'einvoice_id': record.id,
                    'dimension': 'event',
                    'event': event,
                    'detail': (detail or '')[:2000],
                    'attachment_id': attachment.id if attachment else False,
                }
            )

    def _new_uuid(self):
        return str(uuid_lib.uuid4())

    def payload(self):
        self.ensure_one()
        return json.loads(self.payload_json or '{}')


class EInvoiceLine(models.Model):
    """The per-DOCUMENT-LINE toggle (D-13): whether a line of THIS document is an item, a document allowance or a
    charge.
    Never stored on the product (master data) and never on the accounting line (which the engine does not touch)."""

    _name = 'ncollection.einvoice.line'
    _description = 'UAE e-invoice line (per-document toggle)'
    _order = 'einvoice_id, sequence, id'

    einvoice_id = fields.Many2one('ncollection.einvoice', required=True, ondelete='cascade', index=True)
    # empty only when the accounting line was deleted after the document was refused and reopened; what was sent is in
    # the archived payload and XML, never here
    move_line_id = fields.Many2one('account.move.line', ondelete='set null', index=True)
    sequence = fields.Integer()
    name = fields.Char(related='move_line_id.name')
    adjustment = fields.Selection(
        [('allowance', 'Document allowance'), ('charge', 'Document charge')],
        help="Empty = an ordinary item line. A global discount or surcharge is marked here, on this "
        "document, never on the product.",
    )
    reason_code = fields.Char(help="Optional official allowance (UNCL5189) / charge (UNCL7161) reason code.")
    reason = fields.Char()

    _line_unique = models.Constraint('unique(einvoice_id, move_line_id)', 'A line appears once per e-invoice.')

    def _nc_assert_open(self, einvoice):
        if einvoice.locked or einvoice.local_state in ('locally_checked', 'validated'):
            raise UserError(
                self.env._(
                    "The lines of a checked, validated or submitted e-invoice cannot change; prepare it again first."
                )
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('move_line_id') or not vals.get('einvoice_id'):
                raise ValidationError(self.env._("An e-invoice line belongs to a line of its document."))
            self._nc_assert_open(self.env['ncollection.einvoice'].browse(vals['einvoice_id']))
        # never a document taken from the context: it would not have been checked above
        return super(EInvoiceLine, without_unsafe_defaults(self, set())).create(vals_list)

    def write(self, vals):
        if not self.env.su and set(vals) - {'adjustment', 'reason_code', 'reason', 'sequence'}:
            raise UserError(self.env._("Only the document toggle (allowance or charge) of a line can be changed."))
        for line in self:
            self._nc_assert_open(line.einvoice_id)
        return super().write(vals)

    @api.constrains('einvoice_id', 'move_line_id')
    def _check_line_belongs_to_the_document(self):
        for line in self:
            if line.move_line_id and line.move_line_id.move_id != line.einvoice_id.move_id:
                raise ValidationError(self.env._("The line belongs to another accounting document."))


class EInvoiceHistory(models.Model):
    """Append-only status history: who, when, which state, which event. No secret and no document content ever goes
    in."""

    _name = 'ncollection.einvoice.history'
    _description = 'UAE e-invoice status history (append-only)'
    _order = 'id'

    einvoice_id = fields.Many2one('ncollection.einvoice', required=True, ondelete='restrict', index=True)
    at = fields.Datetime(default=fields.Datetime.now, readonly=True)
    actor_id = fields.Many2one('res.users', default=lambda self: self.env.user, readonly=True)
    dimension = fields.Char(readonly=True)
    from_state = fields.Char(readonly=True)
    to_state = fields.Char(readonly=True)
    event = fields.Char(readonly=True, required=True)
    detail = fields.Text(readonly=True)
    response_digest = fields.Char(readonly=True, help="sha256 of a provider response, never the response itself.")
    attachment_id = fields.Many2one('ir.attachment', readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:  # the engine writes history (as sudo); a user can read it and nothing else
            raise AccessError(self.env._("The e-invoice history is written by the e-invoicing engine only."))
        for vals in vals_list:
            vals.setdefault('actor_id', self.env.user.id)
        return super(EInvoiceHistory, without_unsafe_defaults(self, ())).create(vals_list)

    def write(self, vals):
        if vals:  # an empty write is a no-op; any real change is refused
            raise UserError(self.env._("The e-invoice history is append-only."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _nc_history_is_append_only(self):
        raise UserError(self.env._("The e-invoice history is append-only."))


class EInvoiceValidation(models.Model):
    _name = 'ncollection.einvoice.validation'
    _description = 'UAE e-invoice finding'
    _order = 'einvoice_id, layer, id'

    einvoice_id = fields.Many2one('ncollection.einvoice', required=True, ondelete='cascade', index=True)
    layer = fields.Selection(
        [
            ('scope', 'Scope'),
            ('readiness', 'Readiness'),
            ('reconciliation', 'Reconciliation'),
            ('official', 'Official validation'),
            ('asp', 'ASP'),
        ],
        required=True,
    )
    severity = fields.Selection([('error', 'Error'), ('warning', 'Warning')], required=True)
    rule = fields.Char(
        required=True, help="OFFICIAL:<id> is a rule of the pinned PINT-AE Schematron; NCOLLECTION:<name> is ours."
    )
    authority = fields.Char(compute='_compute_authority', store=True)
    subject = fields.Char()
    message = fields.Text()
    spec_version = fields.Char()

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(self.env._("Findings are written by the e-invoicing engine only."))
        return super(EInvoiceValidation, without_unsafe_defaults(self, ())).create(vals_list)

    @api.ondelete(at_uninstall=False)
    def _nc_findings_are_engine_owned(self):
        if not self.env.su:
            raise AccessError(self.env._("Findings are replaced by the e-invoicing engine only."))

    @api.depends('rule')
    def _compute_authority(self):
        for line in self:
            line.authority = (line.rule or '').split(':', 1)[0]
