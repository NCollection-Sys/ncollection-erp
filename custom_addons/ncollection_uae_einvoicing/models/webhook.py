# -*- coding: utf-8 -*-
"""The log of the provider's webhooks: which verified notification came, when, how often, and what it led to.

A webhook of a provider that does not sign its messages is a reason to READ, never a fact (transport._nc_trigger), so
this log is for monitoring and for ignoring repetitions; it is not evidence about a document and is not part of the
regulated archive (rows are removed after RETENTION_DAYS). It never holds a document id: a notification may concern a
document of another customer of the provider."""

from datetime import timedelta

import psycopg2

from odoo import api, fields, models
from odoo.exceptions import UserError

RETENTION_DAYS = 180


class EInvoiceWebhook(models.Model):
    _name = 'ncollection.einvoice.webhook'
    _description = 'UAE e-invoicing provider webhook log'
    _order = 'id desc'
    _rec_name = 'event_type'

    provider_id = fields.Many2one('ncollection.einvoice.provider', required=True, ondelete='cascade', index=True,
                                  readonly=True)
    company_id = fields.Many2one(related='provider_id.company_id', store=True, index=True)
    message_id = fields.Char(string='Event ID', required=True, readonly=True)
    event_type = fields.Char(readonly=True)
    result = fields.Selection(
        [('queued', 'Read again from the provider'), ('unmatched', 'No document of this company')], readonly=True)
    received_at = fields.Datetime(default=fields.Datetime.now, readonly=True)
    last_received_at = fields.Datetime(default=fields.Datetime.now, readonly=True)
    delivery_count = fields.Integer(string='Deliveries', default=1, readonly=True)

    _message_unique = models.Constraint('unique(provider_id, message_id)', 'A webhook event is recorded once.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("The webhook log is written by the e-invoicing engine only."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise UserError(self.env._("The webhook log is written by the e-invoicing engine only."))
        return super().write(vals)

    @api.model
    def _nc_receive(self, provider, event):
        """Record a verified trigger and act on it once. Both happen in the caller's transaction, so the provider is
        told "received" only when the work is queued for good."""
        Log = self.sudo()
        message_id = event.message_id[:200]
        metadata = event.metadata or {}
        if metadata.get('shared_account'):
            # one provider account serves several customers and tells each of them about ALL documents. What is not
            # proven to be this company's leaves no trace here, or its log would show when others send and receive
            if event.status == 'inbound':
                self.env['ncollection.einvoice.inbound']._nc_enqueue_poll(provider, announced=True)
                return
            if event.status != 'participant' and not self.env['ncollection.einvoice.submission'].sudo().search_count(
                    [('provider_id', '=', provider.id), ('asp_document_id', '=', event.asp_document_id)], limit=1):
                return
        if Log.search_count([('provider_id', '=', provider.id), ('message_id', '=', message_id)], limit=1):
            # in SQL: two repeated deliveries at the same moment are both counted
            self.env.cr.execute(
                "UPDATE ncollection_einvoice_webhook SET delivery_count = delivery_count + 1, "
                "last_received_at = now() AT TIME ZONE 'UTC' WHERE provider_id = %s AND message_id = %s",
                (provider.id, message_id))
            Log.invalidate_model(['delivery_count', 'last_received_at'])
            if metadata.get('unidentified'):
                # no event id: the same bytes may be a repeated delivery or a second change, so it is read again
                self.env['ncollection.einvoice.event']._nc_trigger(provider, event)
            return
        try:
            with self.env.cr.savepoint():
                record = Log.create({'provider_id': provider.id, 'message_id': message_id,
                                     'event_type': str((event.metadata or {}).get('event_type') or '')[:64]})
        except psycopg2.errors.UniqueViolation:
            return  # the same event arrived twice at once: the other delivery queues the work, this one is not counted
        record.result = self.env['ncollection.einvoice.event']._nc_trigger(provider, event)

    @api.model
    def _nc_log_inbound(self, provider, asp_document_id):
        """A received document of THIS company, found because a shared account's webhook asked to look."""
        Log, message_id = self.sudo(), ('inbound:%s' % asp_document_id)[:200]
        if not Log.search_count([('provider_id', '=', provider.id), ('message_id', '=', message_id)], limit=1):
            Log.create({'provider_id': provider.id, 'message_id': message_id, 'event_type': 'inbound',
                        'result': 'queued'})

    @api.autovacuum
    def _gc_webhooks(self):
        limit = fields.Datetime.now() - timedelta(days=RETENTION_DAYS)
        self.sudo().search([('last_received_at', '<', limit)], limit=10000).unlink()
