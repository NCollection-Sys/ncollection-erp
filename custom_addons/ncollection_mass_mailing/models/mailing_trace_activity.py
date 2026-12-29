# -*- coding: utf-8 -*-
"""Directive five, R09: what a CAMPAIGN did with each recipient, in that recipient's own chatter and Last Activity.

ONE tracking engine for individual and bulk mail: the contact's chatter (``mail.message`` on the mailing contact /
the contact). Last Activity (mailing_contact_workflow.py) already reads exactly that, so a campaign event recorded
here updates it through the same recompute, and an OLDER event processed later can never overwrite a newer one (the
recompute takes the newest message by date, and each message carries the EVENT's own time, not the processing time).

Source of truth = Odoo's own ``mailing.trace`` (one per recipient per mailing). Events and what they need:
  sent    trace accepted by the mail server (``pending`` / ``sent``: Odoo labels ``sent`` "Delivered" but sets it on
          SMTP acceptance - recorded as SENT, never as delivered); a skipped / cancelled / never-attempted recipient
          (``cancel``, ``outgoing``, ``process``) gets nothing.
  opened  ``open_datetime``     clicked  ``links_click_datetime``     replied  ``reply_datetime``
  bounced ``trace_status = bounce``     failed  ``trace_status = error``
Delivered is never recorded: Community has no reliable delivery confirmation.

Reliability: traces are only MARKED when they change (cheap, inside the sending transaction); a cron records them
in batches of 500 in its own transaction. Idempotent: one message per (trace, event), enforced by a unique index,
so a retry or a second worker cannot duplicate. The note is a log note (no e-mail, no follower notified). Test
traces are ignored. Unsubscribe / blacklist are untouched: a recipient Odoo skipped has no sent trace.
"""
import logging

from psycopg2.errors import UniqueViolation

from markupsafe import Markup, escape

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

BATCH = 500
MAX_ATTEMPTS = 3            # a trace whose event cannot be recorded is retried this many cron runs, then parked
EVENTS = ('sent', 'opened', 'clicked', 'replied', 'bounced', 'failed')
TRACKED = {'trace_status', 'open_datetime', 'reply_datetime', 'links_click_datetime', 'sent_datetime'}


class MailingTrace(models.Model):
    _inherit = 'mailing.trace'

    nc_activity_pending = fields.Boolean(index=True, copy=False, default=False,
                                         help='Changed since its recipient history was last recorded.')
    nc_activity_attempts = fields.Integer(string='Activity Attempts', copy=False, default=0, readonly=True,
                                          help='Failed attempts to record this trace\'s recipient history.')
    nc_activity_error = fields.Char(string='Activity Error', copy=False, readonly=True,
                                    help='Why the recipient history could not be recorded (after the last attempt).')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('is_test_trace'):
                vals['nc_activity_pending'] = True
        return super().create(vals_list)

    def write(self, vals):
        if TRACKED & set(vals) and 'nc_activity_pending' not in vals:
            vals = dict(vals, nc_activity_pending=True)
        return super().write(vals)

    # ------------------------------------------------------------------ which events a trace has reached
    def _nc_events(self):
        self.ensure_one()
        status = self.trace_status
        out = []
        if status in ('pending', 'sent', 'open', 'reply') or (status == 'bounce' and self.sent_datetime):
            out.append(('sent', self.sent_datetime or self.create_date))
        if self.open_datetime:
            out.append(('opened', self.open_datetime))
        if self.links_click_datetime:
            out.append(('clicked', self.links_click_datetime))
        if self.reply_datetime:
            out.append(('replied', self.reply_datetime))
        if status == 'bounce':
            out.append(('bounced', self.write_date))
        if status == 'error':
            out.append(('failed', self.write_date))
        return out

    def _nc_target(self):
        """The record whose chatter receives the history: the mailing contact, or the contact the mailing was sent
        to (res.partner); None for any other recipient model."""
        self.ensure_one()
        if self.model in ('mailing.contact', 'res.partner') and self.res_id:
            record = self.env[self.model].sudo().browse(self.res_id).exists()
            return record or None
        return None

    def _nc_localised(self):
        """The history is written once and read by everyone, so it is written in the language of the person who sent
        the campaign (Odoo's own rule for tracking: the acting user's language), not the cron's."""
        lang = self.mass_mailing_id.user_id.lang or self.mass_mailing_id.create_uid.lang
        return self.with_context(lang=lang) if lang else self

    def _nc_body(self, event):
        mailing = self.mass_mailing_id
        labels = {
            'sent': self.env._('Campaign e-mail sent (accepted by the mail server)'),
            'opened': self.env._('Campaign e-mail opened'),
            'clicked': self.env._('Link clicked in a campaign e-mail'),
            'replied': self.env._('Reply received to a campaign e-mail'),
            'bounced': self.env._('Campaign e-mail bounced'),
            'failed': self.env._('Campaign e-mail could not be sent'),
        }
        parts = [labels[event]]
        if mailing.campaign_id:
            parts.append(self.env._('Campaign: %s', mailing.campaign_id.name))
        parts.append(self.env._('Mailing: %s', mailing.subject or mailing.display_name))
        if self.email:
            parts.append(self.env._('Recipient: %s', self.email))
        if event == 'failed' and self.failure_type:
            parts.append(self.env._('Reason: %s', dict(self._fields['failure_type']._description_selection(
                self.env)).get(self.failure_type, self.failure_type)))
        if self.message_id:
            parts.append(self.env._('Message reference: %s', self.message_id))
        return Markup('<br/>').join(escape(part) for part in parts)

    def _nc_record_activity(self, failed=None):
        """Record every not-yet-recorded event of these traces (idempotent). Returns the number of new messages.
        A duplicate (unique index: another run recorded it first) is skipped; ANY other error is not swallowed as
        "done": the trace id and the error go to ``failed`` (when given) so the cron retries it, or raise."""
        Message = self.env['mail.message'].sudo().with_context(nc_skip_last_activity=True, mail_notrack=True)
        note = self.env.ref('mail.mt_note')
        done = set()
        if self:
            self.env.cr.execute(
                "SELECT nc_trace_id, nc_trace_event FROM mail_message WHERE nc_trace_id = ANY(%s)", [self.ids])
            done = set(self.env.cr.fetchall())
        created = 0
        touched = {}
        for trace in self.sudo():
            if trace.is_test_trace:
                continue
            target = trace._nc_target()
            if target is None:
                continue
            for event, when in trace._nc_events():
                if (trace.id, event) in done:
                    continue
                try:
                    vals = {
                        'model': target._name, 'res_id': target.id, 'message_type': 'notification',
                        'subtype_id': note.id, 'body': trace._nc_localised()._nc_body(event),
                        'date': when or fields.Datetime.now(),
                        'author_id': trace.mass_mailing_id.user_id.partner_id.id or False,
                        'record_name': target.display_name, 'nc_trace_id': trace.id, 'nc_trace_event': event,
                        'subject': trace.mass_mailing_id.subject or False,
                    }
                    with self.env.cr.savepoint():
                        Message.create(vals)
                    created += 1
                    touched.setdefault(target._name, set()).add(target.id)
                except UniqueViolation:
                    _logger.info('campaign activity %s/%s already recorded', trace.id, event)
                except Exception as error:   # noqa: BLE001 - kept for a retry, never marked done
                    if failed is None:
                        raise
                    failed[trace.id] = str(error)[:250]
                    break
        contacts = self.env['mailing.contact'].sudo().browse(sorted(touched.get('mailing.contact', ())))
        if 'res.partner' in touched:
            contacts |= contacts.search([('partner_id', 'in', sorted(touched['res.partner']))])
        contacts._nc_recompute_last_activity()
        return created

    @api.model
    def _cron_nc_record_activity(self, batch=BATCH):
        """Cron: record pending traces in batches (own transaction per batch when run by the scheduler)."""
        total = 0
        tried = []                                   # each trace is attempted at most once per run
        while True:
            traces = self.sudo().search([('nc_activity_pending', '=', True), ('id', 'not in', tried)],
                                        limit=batch, order='id')
            if not traces:
                break
            failed = {}
            tried += traces.ids
            total += traces._nc_record_activity(failed)
            ok = [tid for tid in traces.ids if tid not in failed]
            self.env.cr.execute("UPDATE mailing_trace SET nc_activity_pending = FALSE, nc_activity_attempts = 0, "
                                "nc_activity_error = NULL WHERE id = ANY(%s)", [ok])
            for trace in traces.filtered(lambda t: t.id in failed):
                attempts = trace.nc_activity_attempts + 1
                parked = attempts >= MAX_ATTEMPTS
                # retried by the next cron run; after MAX_ATTEMPTS it is parked (not pending) with its error kept
                self.env.cr.execute(
                    "UPDATE mailing_trace SET nc_activity_attempts = %s, nc_activity_error = %s, "
                    "nc_activity_pending = %s WHERE id = %s", [attempts, failed[trace.id], not parked, trace.id])
                (_logger.error if parked else _logger.warning)(
                    'campaign activity of trace %s not recorded (attempt %s/%s): %s',
                    trace.id, attempts, MAX_ATTEMPTS, failed[trace.id])
            traces.invalidate_recordset(['nc_activity_pending', 'nc_activity_attempts', 'nc_activity_error'])
            if self.env.context.get('nc_activity_one_batch'):
                break
            if self.env.context.get('nc_cron_commit') and hasattr(self.env['ir.cron'], '_commit_progress'):
                self.env['ir.cron']._commit_progress(len(traces))
        return total


class MailMessageTrace(models.Model):
    _inherit = 'mail.message'

    nc_trace_id = fields.Many2one('mailing.trace', index='btree_not_null', ondelete='set null', readonly=True,
                                  copy=False, string='Campaign trace')
    nc_trace_event = fields.Selection([(e, e) for e in EVENTS], readonly=True, copy=False)

    # only the campaign-activity engine (sudo) may tie a message to a trace: a user posting in a chatter must not
    # forge a campaign event or pre-empt the real one through the unique index (security review M2)
    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                vals.pop('nc_trace_id', None)
                vals.pop('nc_trace_event', None)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and ('nc_trace_id' in vals or 'nc_trace_event' in vals):
            vals = {k: v for k, v in vals.items() if k not in ('nc_trace_id', 'nc_trace_event')}
        return super().write(vals)

    def init(self):
        super().init()
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS mail_message_nc_trace_event_uniq
                ON mail_message (nc_trace_id, nc_trace_event) WHERE nc_trace_id IS NOT NULL""")
