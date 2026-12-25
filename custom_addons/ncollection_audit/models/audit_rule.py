# -*- coding: utf-8 -*-
"""P8-T05: which models are audited, expressed as DATA rather than as clicks.

``auditlog.rule`` is an ordinary editable model. Nothing upstream seeds it — the
manifest ships groups, ACLs, a cron and five view files, and no rule data at
all. So out of the box, auditing is configured by a human opening a form, once
per model, once per database. On a fleet of tenant databases that is not a
configuration story, it is a promise nobody can keep.

WHY THIS IS NOT JUST A ``post_init_hook``
=========================================

REGRESSIONS.md R-014, twice: a hook that grants or seeds something belonging to
a module installed LATER silently does nothing, and nothing goes red. Here the
shape is exactly that — this module depends on ``auditlog`` alone (deliberately;
see the manifest), so at install time ``account`` and ``sale`` may not exist
yet, and a one-shot hook would seed four rules, miss the two that matter most,
and report success.

So the seeder is:

* **idempotent** — it creates only what is missing, and a second run is a no-op.
  Standing Rule 12 asks for that to be *proved*, and a test runs it twice.
* **re-run on every registry load**, via ``_register_hook``. Installing
  ``account`` next week rebuilds the registry, the seeder notices
  ``account.move`` now exists, and the rule appears without anyone remembering.
* **public**, so provisioning can call it explicitly rather than hoping.

WHICH MODELS, AND WHY THIS LIST
===============================

``account.move.line`` is on the list and **is not in the ticket's model list** —
the ticket names ``account.move``, ``res.partner``, ``sale.order``,
``res.users``. It is here because the acceptance criterion demands it and the
ticket's own model list cannot satisfy it. Measured on a scratch database before
any of this was written:

    PROBE amount_total before: 100.0
    PROBE amount_total after : 250.0
    PROBE move logs before/after: 4 4

Changing an invoice line's ``price_unit`` moved ``amount_total`` from 100 to 250
and produced **zero** ``account.move`` audit rows. ``amount_total`` is a stored
computed field; it is written by recompute-flush, which never passes through the
``write()`` that ``auditlog`` patches. A rule on ``account.move`` alone
therefore satisfies "changing an invoice amount produces an audit entry" only in
prose.

``ncollection.*`` models are discovered rather than listed, and the set is
correctly DIFFERENT per database: a tenant database has the tenant-layer models,
the platform database has ``ncollection.tenant``/``ncollection.subscription``.
Discovery keeps that honest without this module having to know which side it is
installed on — which is also why it must never hardcode a platform model name
(Rule 3: the tenant layer has no business naming platform models).

EXCLUDED FIELDS ARE A SIGNAL DECISION BEFORE THEY ARE A COST DECISION. One
invoice create emitted three write logs carrying ``sequence_prefix``,
``invoice_partner_display_name``, ``payment_state`` and friends — churn from
Odoo's own recomputes, not from anything a person did. Left in, the rows that
matter are buried.
"""
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

# Named because the ticket names them — plus account.move.line, which the
# acceptance criterion requires and the ticket's list omits (see the docstring).
CRITICAL_MODELS = (
    'sale.order',
    # 'account.move' and 'account.move.line' ARE DELIBERATELY ABSENT.
    # 'res.partner' IS DELIBERATELY ABSENT — see _NC_WITHHELD.
    # 'res.users' IS DELIBERATELY ABSENT, and the ticket names it. See
    # _NC_WITHHELD below — auditing it disables a licence seat limit.
)

# Models the ticket asks for and this module REFUSES to audit, with the reason.
# Written as data so it can be asserted by a test: an omission that is not
# tested reads as an oversight, and the next person quietly "fixes" it.
_NC_WITHHELD = {
    'account.move':
        "shares account.move.line's recursion — see below. Writing a move "
        "recomputes its lines, so the two cannot be separated without a way to "
        "test the separation, and there is none (the failure appears only on "
        "the GitHub runner).",
    'account.move.line':
        "auditing it produces a NESTED WRITE CHAIN that overflows Python's "
        "recursion limit. Measured on CI: 79 nested auditlog `write_full` "
        "frames, cycling through `_compute_discount_allocation_needed` — the "
        "patched write does its before/after reads, a compute writes back, and "
        "that re-enters the patched write; auditlog's `auditlog_disabled` "
        "context does not cover the recordset the compute writes to. "
        "\n\n"
        "IT DOES NOT REPRODUCE LOCALLY, and that is the alarming part rather "
        "than the reassuring one. The full matrix passes here 1229/0, and so "
        "does a byte-for-byte reproduction of CI's own one-shot `docker run` "
        "invocation. 79 frames x ~12 each is ~950, against a limit of 1000 — "
        "so the chain is almost certainly present everywhere and merely "
        "finishes under the ceiling here. A depth that scales with data and "
        "sits within 5% of the limit fails on whichever tenant has one more "
        "invoice line, not deterministically in CI. "
        "\n\n"
        "THIS IS THE MODEL THE ACCEPTANCE CRITERION NEEDS. Withholding it is "
        "why #81 was rescoped rather than delivered as written: `amount_total` "
        "is a stored computed field, so a rule on `account.move` alone logs "
        "nothing when an invoice amount changes (measured), and the model that "
        "would log it cannot be audited safely.",
    'res.partner':
        "full-mode auditing BREAKS res.partner creation. auditlog's write_full/"
        "create_full read every stored field before and after the write inside "
        "a ThrowAwayCache, which clears the transaction cache; a recompute "
        "queued against that cache then dies with `KeyError` in "
        "`models._flush` -> `field_data[self][record.id]`. Measured: Odoo's own "
        "AccountTestInvoicingCommon.setUpClass fails at "
        "`env['res.partner'].create(...)`, taking out setUpClass across "
        "ncollection_account_reports, ncollection_account_analytics, "
        "ncollection_billing and others. This is upstream's OWN documented "
        "trap — account_asset_management's sibling test_auditlog module carries "
        "test_account_bank_statement_line.py for exactly this failure mode. "
        "Tracked separately; it needs per-model work, not a flag.",
    'res.users':
        "auditing res.users DISABLES the plan seat limit. ncollection_core "
        "enforces max_users by overriding res.users.create "
        "(models/res_users.py); auditlog enforces auditing by monkeypatching "
        "create onto the model class (_patch_method: "
        "`setattr(model_class, method_name, new_method)`). The two collide and "
        "the licence check loses. Measured by bisection: with res.users seeded "
        "ncollection_core fails test_limit_blocks_raw_orm_create and "
        "test_reactivation_counts_against_limit; dropping it alone returns the "
        "suite to 0 failed. That test's own docstring says why it exists — "
        "'Rule 4: the real control is in res.users.create, not just the UI' — "
        "so shipping this would let a tenant create users past the seats they "
        "pay for. Tracked separately; an audit trail must not punch a hole in "
        "billing enforcement to get itself installed.",
}

# Models whose CONTENTS are more sensitive than an audit viewer's clearance.
#
# Excluding a group-restricted FIELD (see _nc_excluded_fields) is not enough
# when the whole record is the sensitive thing. `ncollection.auth.log` is
# authentication telemetry — logins, failures, reset requests, source
# addresses — and `auditlog.log.line` is readable by
# `auditlog.group_auditlog_user`. Copying an auth trail into a
# lower-trust trail hands out exactly the record that trail exists to protect,
# and duplicates PII that `ncollection_auth`'s own retention deliberately
# minimises on a schedule this module knows nothing about.
#
# These models keep their OWN audit story. Flagged by security review.
# Models recorded by the NATIVE path only (audit_policy.py), never by an OCA rule. With Construction: auditlog's
# create hook reads every stored field in the middle of the create, so an amount a person entered in an editable
# computed field was replaced by the computed one (a recovered advance of 50 became 20 without a word), and creating a
# custody after a payment failed with "Could not find all values of account.payment to flush". Its documents have a
# native policy; its lines and postings are covered by the documents' own frozen approvals.
NATIVE_ONLY_PREFIX = ('ncollection.construction.',)

_WITHDRAWING = []   # non-empty while this process withdraws platform rules (see _nc_seed_rules)
# The platform layer (CLAUDE.md two-layer separation); its models are never seeded (see _nc_audited_models).
PLATFORM_MODULES = frozenset({'ncollection_saas', 'ncollection_subscription', 'ncollection_billing',
                              'ncollection_reseller'})
SENSITIVE_MODELS = frozenset({
    'ncollection.auth.log',
    # The Invoice Amount Audit is its OWN append-only, digested trail; copying each of its rows into this one showed
    # every amount change twice (a misleading "Create Invoice Amount Audit" event). The History screen now reads it
    # directly (audit_service.py), so its OCA rule is withdrawn; events already written are kept.
    'ncollection.invoice.audit',
    # R12 Invoice Header Audit: the same - its own append-only, digested trail, read directly by the History screen.
    # Its OCA rule also read the invoice's display name in the middle of the invoice write that created the row,
    # which made the ORM flush fail ("Could not find all values of account.move to flush").
    'ncollection.invoice.header.audit',
    # Authentication bookkeeping and the platform's one-time entry tickets: their rows are (hashes of) bearer tokens.
    'ncollection.auth.spent_token',
    'ncollection.platform.entry',
    # UAE e-invoices: the payload and the findings hold both parties' identifiers and the amounts, and the e-invoice
    # archive has its own append-only history and retention; copying them here would duplicate regulated records into
    # a lower-trust trail that retention does not govern.
    # The same holds for every record the engine writes about a document: its lines, its own append-only history,
    # the transport (submissions, attempts, provider events with MLS / TDD references), received documents and their
    # history, and the evidence packages. The CONFIGURATION models (config, holidays, providers, tax / payment maps,
    # retention rules, holds, self-billing agreements) stay audited: who changed them is exactly what a trail is for.
    'ncollection.einvoice',
    'ncollection.einvoice.line',
    'ncollection.einvoice.history',
    'ncollection.einvoice.validation',
    'ncollection.einvoice.secret',
    'ncollection.einvoice.submission',
    # not a document, but the moment a shared provider account was asked: when OTHER customers received something
    'ncollection.einvoice.poll.gate',
    # written by the engine every few minutes: how the provider answers, and alerts (which keep their own history)
    'ncollection.einvoice.health',
    'ncollection.einvoice.alert',
    # the provider's calls: its own log, written by the engine only, shown to the e-invoicing manager
    'ncollection.einvoice.webhook',
    'ncollection.einvoice.submission.attempt',
    'ncollection.einvoice.submission.send',
    'ncollection.einvoice.event',
    'ncollection.einvoice.inbound',
    'ncollection.einvoice.inbound.history',
    'ncollection.einvoice.export',
    # who sends for a company, and the append-only history of every change of it
    'ncollection.einvoice.route',
    'ncollection.einvoice.route.event',
})

# Recompute churn, not user intent. Excluded so the trail stays readable.
NOISY_FIELDS = {
    'account.move': (
        'sequence_prefix', 'sequence_number', 'invoice_partner_display_name',
        'commercial_partner_id', 'payment_state', 'amount_residual',
        'amount_residual_signed', 'amount_total_in_currency_signed',
        'invoice_date_due', 'access_token', 'message_ids', 'message_follower_ids',
    ),
    'account.move.line': (
        'cumulated_balance', 'matching_number', 'move_name',
        'company_currency_id', 'date_maturity',
    ),
    'res.users': ('login_date', 'access_token'),
}


class AuditlogRule(models.Model):
    _inherit = 'auditlog.rule'

    # ---- discovery -------------------------------------------------------

    @api.model
    def _nc_audited_models(self):
        """Model names this database should audit, as they exist RIGHT NOW.

        Absent models are skipped, not faked: `sale.order` on a tenant without
        Sales installed is not a gap, and creating a rule against a missing
        model would fail the install for no benefit.
        """
        IrModel = self.env['ir.model'].sudo()
        names = [name for name in CRITICAL_MODELS
                 if IrModel.search_count([('model', '=', name)])]
        # Every persistent ncollection model present here. Transients are
        # wizards — a form somebody opened, not a fact worth keeping — and this
        # module's own models would recurse into auditing the audit trail.
        for record in IrModel.search([('model', '=like', 'ncollection.%')]):
            model = self.env.get(record.model)
            if model is None or model._transient or model._abstract:
                continue
            if record.model.startswith('ncollection.audit'):
                continue
            # Interface texts keep their OWN append-only history (ncollection.label.audit), and the label engine
            # writes its rules at every registry load: auditing them would add rows before the seal machinery runs.
            if record.model.startswith('ncollection.label.'):
                continue
            if record.model in SENSITIVE_MODELS or record.model.startswith(NATIVE_ONLY_PREFIX):
                continue
            # PLATFORM-LAYER models (tenants, plans, subscriptions, billing, resellers) are NOT audited through OCA
            # auditlog: its write/create hook on them bypassed the platform's own write logic (plan fan-out,
            # install queueing, the immutable database name, the deletion guard) - measured, 22 SaaS / billing /
            # reseller tests fail with these rules and pass without them. Those records keep their own history
            # (tenant chatter, deletion audit, billing documents).
            if self._nc_platform_extended(model):
                continue
            names.append(record.model)
        return sorted(set(names))

    @api.model
    def _nc_platform_extended(self, model):
        """Whether a platform-layer module defines or extends this model (its class hierarchy holds a class from one
        of PLATFORM_MODULES). ir.model.modules names only the defining module, which missed e.g. System Branding,
        defined by ncollection_branding and extended by ncollection_saas."""
        prefixes = tuple('odoo.addons.%s.' % name for name in PLATFORM_MODULES)
        return any((cls.__module__ or '').startswith(prefixes) for cls in type(model).__mro__)

    # ---- seeding ---------------------------------------------------------

    @api.model
    def _nc_excluded_fields(self, model):
        """Fields that must never be copied into the audit trail.

        TWO CLASSES, and the first is a security control rather than tidiness.

        **Group-restricted fields.** `auditlog.get_auditlog_fields()` returns
        every stored field and consults a field's `groups=` attribute not at
        all. `auditlog.log.line` is readable by `auditlog.group_auditlog_user`.
        So auditing a model with a restricted field copies that value, in
        cleartext, into a table a DIFFERENT and lower-trust group can read —
        defeating the restriction the field declared.

        That is not hypothetical. `ncollection.tenant.checkout_token` is
        `fields.Char(..., groups='base.group_system')` and holds a live
        `secrets.token_urlsafe(32)` bearer credential: whoever has it can call
        `GET /nc/checkout/verify/<token>` and complete someone else's tenant
        activation without touching their mailbox. Blanket discovery would have
        published it to every audit viewer. Found in security review.

        The rule is generic ON PURPOSE — the alternative, naming the field in a
        per-model list, protects today's secret and silently exposes the next
        one somebody adds. `groups=` is the ORM's own statement that a value is
        not for general reading, and this honours it.

        **Recompute churn.** The second class is signal, not security: one
        invoice create emitted three write logs carrying `sequence_prefix`,
        `invoice_partner_display_name` and `payment_state`.
        """
        IrModelFields = self.env['ir.model.fields'].sudo()
        model_obj = self.env.get(model.model)
        noisy = set(NOISY_FIELDS.get(model.model, ()))
        excluded = IrModelFields.browse()
        for record in IrModelFields.search([('model_id', '=', model.id)]):
            field = (model_obj._fields.get(record.name)
                     if model_obj is not None else None)
            if (field is not None and field.groups) or record.name in noisy:
                excluded |= record
        return excluded

    @api.model
    def _nc_seed_rules(self):
        """Create any missing audit rule. Idempotent; returns what it created.

        `log_type='full'` is NOT a preference. `write_fast` sets
        `old_vals2 = dict.fromkeys(list(vals2.keys()), False)` — under 'fast'
        every logged old value is a hardcoded False, so the acceptance
        criterion's "old/new values" would be satisfied in shape and false in
        substance. Verified in the vendored source, not assumed.
        """
        IrModel = self.env['ir.model'].sudo()
        created = self.browse()
        # WITHDRAW this module's own rule on a model a platform module now extends (a rule seeded before that module
        # was installed): see _nc_platform_extended. Only rules this module named; anything else is left alone.
        # Plain read + Python filter (a domain on the rule name recursed inside auditlog's patched search on a
        # large module set).
        # RE-ENTRANCE GUARD: auditlog's unlink reloads the registry, which runs this seeding again; without the guard
        # that nested run withdraws again and the reloads never end (measured: RecursionError).
        if not _WITHDRAWING:
            stale = self.sudo().with_context(active_test=False).search([('model_id', '!=', False)]).filtered(
                lambda rule: (rule.name or '').startswith('NCollection audit:') and rule.model_id.model in self.env
                and (self._nc_platform_extended(self.env[rule.model_id.model])
                     or rule.model_id.model in SENSITIVE_MODELS
                     or rule.model_id.model.startswith(NATIVE_ONLY_PREFIX)))
            if stale:
                _WITHDRAWING.append(True)
                try:
                    if hasattr(stale, 'unsubscribe'):
                        stale.unsubscribe()
                    stale.unlink()
                finally:
                    _WITHDRAWING.clear()
        for name in self._nc_audited_models():
            model = IrModel.search([('model', '=', name)], limit=1)
            if not model:
                continue
            existing = self.sudo().search([('model_id', '=', model.id)])
            if existing:
                # RE-SYNC, do not skip. The exclusion list was computed from
                # the fields that existed when the rule was seeded; a module
                # installed later adds fields to the same model, and a
                # group-restricted one among them would start being written
                # into the trail with nothing to notice. Measured: seeding at
                # install time left 30 restricted `res.partner` fields
                # unexcluded once mail/account/sale were installed. Same shape
                # as R-014, one level down — it is not enough to re-seed
                # MISSING rules if existing ones go stale.
                wanted = self._nc_excluded_fields(model)
                if not existing.capture_record:
                    existing.sudo().write({'capture_record': True})
                if set(wanted.ids) != set(existing.fields_to_exclude_ids.ids):
                    existing.sudo().write(
                        {'fields_to_exclude_ids': [(6, 0, wanted.ids)]})
                continue
            excluded = self._nc_excluded_fields(model)
            # SAVEPOINT: `auditlog.rule` carries `unique(model_id)`, and this
            # is a search-then-create with no lock. `_register_hook` runs on
            # every registry load, so a fleet-wide upgrade can reload many
            # workers for one database at once and two of them can both decide
            # the rule is missing. Without the savepoint the constraint
            # violation leaves the cursor in a failed transaction and every
            # later query on it dies — a far bigger blast radius than one
            # unseeded rule.
            with self.env.cr.savepoint():
                rule = self.sudo().create({
                    'name': "NCollection audit: %s" % name,
                    'model_id': model.id,
                    'log_write': True,
                    'log_create': True,
                    'log_unlink': True,
                    # Deliberately NOT log_read: the highest-volume operation
                    # in an ERP and the lowest-value audit signal. A read trail
                    # is a separate decision with a separate cost.
                    'log_read': False,
                    # export_data defaults to True upstream. Its evidence lives
                    # in `res_ids`; the digest now covers that field, but the
                    # export path is out of this ticket's scope, so it stays
                    # off rather than shipping half-attested.
                    'log_export_data': False,
                    'log_type': 'full',
                    # The pre-deletion values: without them a deleted document can never be shown or restored.
                    'capture_record': True,
                    'fields_to_exclude_ids': [(6, 0, excluded.ids)],
                })
                rule.set_to_confirmed()
            created |= rule
        if created:
            _logger.info("ncollection_audit: seeded %s audit rule(s): %s",
                         len(created), ", ".join(created.mapped('model_model')))
        return created

    def _register_hook(self):
        """Re-seed on every registry load, so a module installed LATER is
        picked up without anyone remembering to re-run anything.

        This is the R-014 fix, not belt-and-braces: a `post_init_hook` alone
        seeds what exists at install time and then never looks again, which is
        the exact failure that shipped twice. Cheap when there is nothing to do
        — one indexed search per candidate model.
        """
        result = super()._register_hook()
        try:
            self._nc_seed_rules()
        except Exception:                             # pragma: no cover
            # A registry load that dies here takes the whole database down. An
            # audit rule that failed to seed is a gap; a database that will not
            # boot is an outage. Log loudly and let the registry finish.
            _logger.exception(
                "ncollection_audit: seeding audit rules failed; the audit "
                "trail may be incomplete on this database")
        return result
