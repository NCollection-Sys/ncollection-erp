# -*- coding: utf-8 -*-
"""How the access to a company's ASP is doing: its last answer, what refuses it, and until when it is left alone.

One row per provider, written by the jobs that call it. It holds no document, no text from the provider and nothing
about other customers of a shared account: a look asked for by a webhook of such an account is never noted here.

A failure of the ACCESS (credentials refused, too many requests, no connection) concerns every document alike, so it is
held once, here, instead of every document finding it out for itself: while a hold runs nobody asks the provider, and
the waiting work is asked again when it ends. The hold grows with each failure (lib/backoff.py), honours the provider's
Retry-After, and ends at once when an administrator changes a credential, restarts a submission or checks the
connection."""

import logging
from datetime import timedelta

import psycopg2

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..lib import adapter_contract as contract
from ..lib import backoff

_logger = logging.getLogger(__name__)

HOLDS = {'authentication': 3600, 'rate_limited': 3600, 'connectivity': 900}  # kind -> longest hold in seconds
FAILURE_KINDS = [
    ('authentication', 'Credentials refused'),
    ('configuration', 'Not usable as configured'),
    ('rate_limited', 'Too many requests'),
    ('connectivity', 'Not reachable'),
    ('unexpected', 'Unexpected answer'),
]
_BUSY = (psycopg2.errors.LockNotAvailable, psycopg2.errors.SerializationFailure)


class EInvoiceHealth(models.Model):
    _name = 'ncollection.einvoice.health'
    _description = 'UAE e-invoicing provider access'
    _rec_name = 'provider_id'

    provider_id = fields.Many2one('ncollection.einvoice.provider', required=True, ondelete='cascade', readonly=True)
    company_id = fields.Many2one(related='provider_id.company_id')
    last_success_at = fields.Datetime(string='Last answer', readonly=True)
    failure_kind = fields.Selection(FAILURE_KINDS, readonly=True)
    failure_code = fields.Char(readonly=True)
    failing_since = fields.Datetime(readonly=True)
    failures = fields.Integer(string='Failures in a row', readonly=True)
    hold_until = fields.Datetime(string='Asked again at', readonly=True)

    _provider_unique = models.Constraint('unique(provider_id)', 'A provider has one health record.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("The provider's health is recorded by the e-invoicing engine only."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._("The provider's health is recorded by the e-invoicing engine only."))
        return super().write(vals)

    @api.model
    def _nc_of(self, provider):
        return self.sudo().search([('provider_id', '=', provider.id)], limit=1)

    @api.model
    def _nc_held_until(self, provider, kinds=None):
        """The moment the provider may be asked again, or False when it may be asked now."""
        row = self._nc_of(provider)
        if row.hold_until and row.hold_until > fields.Datetime.now() and (not kinds or row.failure_kind in kinds):
            return row.hold_until
        return False

    @api.model
    def _nc_note(self, provider, error=None):
        """The provider answered (``error`` None or about one document only), or the access failed. Never makes the
        calling job fail or wait: if another job is writing the row at this moment, that one's word is enough."""
        kind = contract.failure_kind(error) if error else None
        row, now = self._nc_of(provider), fields.Datetime.now()
        if not kind:
            if error and (error.category == contract.ErrorCategory.TRANSIENT or error.code in contract.LOCAL_CODES):
                return  # nobody was asked, or "does not show the document yet" proves neither
            if row and not row.failure_kind and row.last_success_at \
                    and now - row.last_success_at < timedelta(minutes=1):
                return
            vals = dict(self._nc_blank(), last_success_at=now)
        else:
            failures = (row.failures if row.failure_kind == kind else 0) + 1
            hold = now + timedelta(seconds=backoff.delay(
                failures, 'provider-%s' % provider.id, error.retry_after, cap=HOLDS[kind])) if kind in HOLDS else False
            vals = {'failure_kind': kind, 'failure_code': str(error.code)[:64], 'failures': failures,
                    'failing_since': row.failing_since if row.failure_kind == kind else now, 'hold_until': hold}
        self._nc_store(provider, vals)

    @staticmethod
    def _nc_blank():
        return {'failure_kind': False, 'failure_code': False, 'failures': 0, 'failing_since': False,
                'hold_until': False}

    @api.model
    def _nc_store(self, provider, vals):
        cr = self.env.cr
        self.env.flush_all()
        try:
            with cr.savepoint(flush=False):
                cr.execute('SELECT id FROM ncollection_einvoice_health WHERE provider_id = %s FOR UPDATE NOWAIT',
                           (provider.id,), log_exceptions=False)
                row = cr.fetchone()
                if row:
                    self.sudo().browse(row[0]).write(vals)
                    self.env.flush_all()
                    return
        except _BUSY:
            self.env.invalidate_all(flush=False)
            return
        # the first word about this provider; when two arrive at once the second is dropped
        try:
            with cr.savepoint(flush=False):
                self.sudo().create(dict(vals, provider_id=provider.id))
                self.env.flush_all()
        except psycopg2.errors.UniqueViolation:
            self.env.invalidate_all(flush=False)

    @api.model
    def _nc_release(self, provider):
        """An administrator acted: ask again now. The failure itself stays until the provider answers."""
        row = self._nc_of(provider)
        if row.hold_until:
            row.write({'hold_until': False})
