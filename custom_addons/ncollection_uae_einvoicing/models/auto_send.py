# -*- coding: utf-8 -*-
"""Send automatically after posting: the four steps a person takes (prepare, XML, official validation, submit), in a
background job, for companies that switched it on. Nothing is relaxed: each step is the same guarded method, a document
the rules refuse stops where it is and says why, and a connection whose production is not confirmed sends nothing."""

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import plaintext2html

from odoo.addons.queue_job.exception import RetryableJobError

CHANNEL = 'root.einvoice'
VALIDATOR_RETRY = 15 * 60


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        for move in posted.filtered(lambda m: m.move_type in ('out_invoice', 'out_refund')):
            if move._nc_auto_send_config():
                move.sudo().with_delay(
                    channel=CHANNEL, description='Send an e-invoice after posting',
                    identity_key='nc-einv-auto-%s' % move.id)._nc_job_auto_send()
        return posted

    def _nc_auto_send_config(self):
        config = self.env['ncollection.einvoice.config'].sudo().search(
            [('company_id', '=', self.company_id.id), ('enabled', '=', True), ('auto_send', '=', True)], limit=1)
        return config if config and self.env['ncollection.einvoice']._nc_licensed() else config.browse()

    def _nc_job_auto_send(self):
        self.ensure_one()
        move = self.sudo().with_company(self.company_id)
        if move.state != 'posted' or not move._nc_auto_send_config():
            return 'not wanted any more'
        Record = self.env['ncollection.einvoice'].sudo().with_company(move.company_id)
        record = Record.search([('move_id', '=', move.id)], order='revision desc', limit=1)
        if record.submission_state and record.submission_state != 'not_submitted':
            return 'sent already'
        try:
            with self.env.cr.savepoint():
                record = record or Record.create({'move_id': move.id})
                record.action_prepare()
            if record.local_state == 'not_required' or record.scope_state == 'not_required':
                return 'not required'
            if record.local_state != 'ready':
                return move._nc_auto_send_stopped(record, '\n'.join(
                    record.validation_ids.filtered(lambda v: v.severity == 'error').mapped('message')))
            with self.env.cr.savepoint():
                record.action_generate_xml()
            with self.env.cr.savepoint():
                record.action_validate()
            if record.local_state == 'locally_checked':
                raise RetryableJobError('The official validation is not available', seconds=VALIDATOR_RETRY)
            if record.local_state != 'validated':
                return move._nc_auto_send_stopped(record, '\n'.join(
                    record.validation_ids.filtered(lambda v: v.severity == 'error').mapped('message')))
            with self.env.cr.savepoint():
                record.action_submit()
        except UserError as exc:
            return move._nc_auto_send_stopped(record, str(exc))
        return 'queued'

    def _nc_auto_send_stopped(self, record, reason):
        """Said on the invoice, and as a to-do to the person responsible for the company's alerts."""
        text = self.env._("The e-invoice was not sent automatically: %s", reason or self.env._("it is not ready"))
        self.message_post(body=plaintext2html(text), subtype_xmlid='mail.mt_note')
        user = self._nc_auto_send_config().alert_user_id
        if user.active and not self.activity_ids.filtered(lambda a: a.user_id == user and a.automated):
            self.activity_schedule('mail.mail_activity_data_todo', user_id=user.id,
                                   summary=self.env._("E-invoice not sent"), note=plaintext2html(text))
        if record.exists():
            record._log('auto_send_stopped', reason)
        return 'stopped'

    def _nc_job_email_copy(self):
        """The PDF of a document whose buyer cannot receive it electronically."""
        self.ensure_one()
        move = self.sudo().with_company(self.company_id)
        if move.state != 'posted' or not move.partner_id.email or move.is_move_sent:
            return 'nothing to send'
        self.env['account.move.send'].sudo()._generate_and_send_invoices(move, sending_methods=['email'])
        return 'sent'


class EInvoicePdfCopy(models.Model):
    _inherit = 'ncollection.einvoice'

    def _transition(self, dimension, new_state, event, detail='', response_digest=None, attachment=None):
        before = {record: record[dimension] for record in self}
        result = super()._transition(dimension, new_state, event, detail=detail, response_digest=response_digest,
                                     attachment=attachment)
        if dimension == 'exchange_state' and new_state == 'report_only':
            for record in self.filtered(lambda r: before[r] != new_state and not r.is_test_environment):
                if self.env['ncollection.einvoice.config'].sudo().search_count(
                        [('company_id', '=', record.company_id.id), ('email_pdf_copy', '=', True)], limit=1):
                    record.move_id.sudo().with_delay(
                        channel=CHANNEL, description='E-mail the PDF copy of an e-invoice',
                        identity_key='nc-einv-copy-%s' % record.move_id.id)._nc_job_email_copy()
        return result
