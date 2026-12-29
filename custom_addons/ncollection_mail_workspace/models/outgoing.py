"""REQ-05 (after e3c808bb): one Sent view and one outgoing history for every way the workspace sends e-mail.

Root cause (measured on Fresh Origin): only the workspace composer wrote a row to the mailbox (``nc.mail.message``
direction ``out``). An e-mail written from a Contact or a Mailing Contact (Odoo's composer -> ``mail.mail`` +
``mail.notification``) and every campaign e-mail (``mail.mail`` + ``mailing.trace``) left nothing in the mailbox, and
Odoo deletes such a ``mail.mail`` after sending (auto_delete). The provider's own Sent folder holds a copy only if the
provider saves one (SMTP never does by itself), so the Sent view showed a random subset.

Now:
* ``mail.mail._postprocess_sent_message`` - the one point every send passes, right after the SMTP hand-off and BEFORE
  auto-delete - records ONE outgoing row per e-mail in the mailbox whose address it was sent from (same company only;
  an address several companies use is skipped rather than guessed). Idempotent by ``mail_mail_id`` and Message-ID.
  A campaign e-mail keeps its mailing link and no copy of the body (the mailing holds it).
* A provider Sent-folder copy of an e-mail recorded here is NOT stored again (imap_sync.py): one logical Sent item.
* A delivery report that PROVES a permanent failure of a recorded e-mail (its Message-ID in In-Reply-To / References,
  ``Action: failed`` / ``5.x.x`` / ``X-Failed-Recipients``) marks that e-mail bounced, the campaign trace through
  Odoo's own ``set_bounced``, and a Contact e-mail's notification for that recipient. A delay changes nothing.
* An e-mail sent from the workspace composer is logged once in the recipient Contact's chatter and its mailing
  contacts' (Last Activity); Contact and campaign e-mails already are, by Odoo / the trace activity.
Statistics read ``nc_origin`` so nothing is counted twice (dashboard.py).
"""
import logging
from datetime import timedelta

from odoo import api, fields, models, tools
from odoo.tools import email_normalize, email_split

_logger = logging.getLogger(__name__)

ORIGINS = [('workspace', 'Email Marketing composer'), ('chatter', 'Contact e-mail'), ('campaign', 'Campaign'),
           ('system', 'Other application e-mail'), ('provider', 'Provider copy')]


class NcMailMessageOutgoing(models.Model):
    _inherit = 'nc.mail.message'

    nc_origin = fields.Selection(ORIGINS, string='Sent through', index=True, readonly=True)
    mailing_id = fields.Many2one('mailing.mailing', string='Campaign', index='btree_not_null', readonly=True,
                                 ondelete='set null')
    nc_res_model = fields.Char('Related document model', readonly=True)
    nc_res_id = fields.Many2oneReference('Related document', model_field='nc_res_model', readonly=True)
    nc_bounced = fields.Boolean('Bounced', index=True, readonly=True)
    nc_bounce_message_id = fields.Many2one('nc.mail.message', string='Delivery report', readonly=True,
                                           ondelete='set null')
    nc_provider_copy = fields.Boolean('Also in the provider Sent folder', readonly=True)

    @api.model
    def _nc_match_without_id(self, mailbox, vals):
        """A provider Sent copy with NO Message-ID (rare: some clients strip it) is the same e-mail as one of our
        rows only when everything else agrees: this mailbox, same subject, same recipients (normalised set), sent
        within 10 minutes, not yet matched. Anything less certain is stored as its own row, never merged."""
        when = fields.Datetime.to_datetime(vals.get('date')) if vals.get('date') else None
        if not when:
            return self.browse()
        subject = (vals.get('subject') or '').replace('\r', ' ').replace('\n', ' ')[:500]
        wanted = {email_normalize(a) for a in email_split(vals.get('to') or '')} - {False, None}
        if not wanted:
            return self.browse()
        span = timedelta(minutes=10)
        found = self.search([('mailbox_id', '=', mailbox.id), ('direction', '=', 'out'), ('state', '=', 'sent'),
                             ('nc_provider_copy', '=', False), ('subject', '=', subject),
                             ('date', '>=', when - span), ('date', '<=', when + span)], limit=20)
        found = found.filtered(lambda m: {email_normalize(a) for a in email_split(m.email_to or '')} - {False, None}
                               == wanted)
        return found if len(found) == 1 else self.browse()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('direction', 'out') == 'out':
                vals.setdefault('nc_kind', 'outgoing')
                if not vals.get('nc_origin'):
                    vals['nc_origin'] = 'workspace'    # the composer's own rows
        return super().create(vals_list)

    # ------------------------------------------------------------------ 05-C
    def _nc_log_on_contacts(self):
        """One log line per recipient Contact (and its mailing contacts) for an e-mail sent from the composer."""
        for msg in self.filtered(lambda m: m.direction == 'out' and m.state == 'sent' and m.nc_origin == 'workspace'):
            partners = msg.partner_id
            if not partners:
                Partner = self.env['res.partner'].sudo()
                for address in {email_normalize(a) for a in email_split(msg.email_to or '')} - {False, None}:
                    found = Partner.search([('email_normalized', '=', address),
                                            ('company_id', 'in', [False, msg.company_id.id])], limit=2)
                    if len(found) == 1:
                        partners |= found
            body = self.env._('E-mail sent from %(mailbox)s: %(subject)s', mailbox=msg.mailbox_id.email,
                              subject=msg.subject or self.env._('(no subject)'))
            for partner in partners:
                partner.sudo()._message_log(body=body, subject=msg.subject, message_type='email_outgoing')
                for contact in self.env['mailing.contact'].sudo().search([('partner_id', '=', partner.id)]):
                    contact._message_log(body=body, subject=msg.subject, message_type='email_outgoing')

    # ------------------------------------------------------------------ Email Status of the last e-mail
    @api.model
    def _nc_note_reply(self, message_ids, sender, date=None):
        """An answer read from the mailbox marks the e-mail it answers as replied: the campaign trace (Odoo marks it
        only for mail that enters through its own gateway) or the individual e-mail's row."""
        date = min(fields.Datetime.to_datetime(date) or fields.Datetime.now(), fields.Datetime.now())
        self.env['mailing.trace']._nc_mark_replied(message_ids, sender, date)
        self.env['nc.email.track']._nc_mark_replied(message_ids, sender, date)

    # ------------------------------------------------------------------ the status shown under a sent e-mail
    def _nc_is_sent(self):
        self.ensure_one()
        return (self.direction == 'out' and self.state in ('sent', 'failed')
                or self.direction == 'in' and self.folder_kind == 'sent')

    def _nc_sent_recipients(self):
        """Status per recipient of an e-mail of the Sent folder. The caller checked that the user may read it."""
        self.ensure_one()
        Dashboard = self.env['ncollection.marketing.dashboard']
        if self.nc_origin == 'campaign' and self.message_id:
            traces = self.env['mailing.trace'].sudo().search([('message_id', '=', self.message_id)])
            if traces:
                return Dashboard._nc_trace_recipients(traces)
        emails = Dashboard._nc_addresses(self.email_to, self.email_cc, self.email_bcc)
        failed = {}
        if self.state == 'failed':
            failed = dict.fromkeys(emails, self.failure_reason or '')
        elif self.nc_bounced and len(emails) == 1:
            failed = {emails[0]: self.sudo().nc_bounce_message_id.subject or ''}
        return Dashboard._nc_recipient_states(emails, self.message_id, self.date, failed=failed)

    def _nc_sent_body(self):
        """A campaign's row keeps no copy of the body: what this recipient got is rebuilt from the campaign."""
        self.ensure_one()
        if not self.body_html and self.nc_origin == 'campaign':
            trace = self.message_id and self.env['mailing.trace'].sudo().search(
                [('message_id', '=', self.message_id)], limit=1)
            if trace:
                return self.env['ncollection.marketing.dashboard']._nc_campaign_body(trace)
            return self.sudo().mailing_id.body_html or ''
        return self.body_html or ''

    def _nc_sent_values(self):
        self.ensure_one()
        return {
            'subject': self.subject or '', 'from': self.email_from or '', 'to': self.email_to or '',
            'cc': self.email_cc or '', 'date': fields.Datetime.to_string(self.date), 'body': self._nc_sent_body(),
            'attachments': self.env['ncollection.marketing.dashboard']._nc_sent_files(self.attachment_ids),
            'campaign': False, 'recipients': self._nc_sent_recipients()}

    # ------------------------------------------------------------------ 05-B: bounce evidence
    def _nc_apply_delivery_failure(self, report, parsed, refs):
        """``self`` = the mailbox's outgoing rows named by the report. Only a PROVEN permanent failure counts."""
        from .classify import delivery_failure, is_system_sender
        hard, recipients = delivery_failure(parsed)
        # Trust: a report must come from a mail system (MAILER-DAEMON / postmaster ...) or carry the null
        # Return-Path a real DSN has (RFC 3464); anyone else writing "5.1.1" proves nothing.
        return_path = str(parsed.get('Return-Path', '') or '').strip()
        trusted = is_system_sender(report.email_from) or return_path == '<>'
        if not hard or not trusted or not recipients:
            return False
        sent = self.filtered(lambda m: m.direction == 'out' and not m.nc_bounced)
        if not sent:
            return False
        sent.write({'nc_bounced': True, 'nc_bounce_message_id': report.id})
        # Only the Message-IDs of THIS mailbox's own outgoing rows, never ids the report merely names (refs).
        ids = [i for i in sent.mapped('message_id') if i]
        if ids and 'mailing.trace' in self.env:
            traces = self.env['mailing.trace'].sudo().search([('message_id', 'in', ids),
                                                              ('trace_status', '!=', 'bounce')])
            traces = traces.filtered(lambda t: email_normalize(t.email or '') in recipients)
            if traces:
                traces.set_bounced(bounce_message=(report.subject or '')[:250])
        if ids and recipients:
            messages = self.env['mail.message'].sudo().search([('message_id', 'in', ids)])
            notifs = self.env['mail.notification'].sudo().search([
                ('mail_message_id', 'in', messages.ids), ('notification_type', '=', 'email'),
                ('notification_status', 'in', ('sent', 'pending', 'ready'))])
            notifs = notifs.filtered(lambda n: email_normalize(n.res_partner_id.email or n.mail_email_address or '')
                                     in recipients)
            if notifs:
                notifs.write({'notification_status': 'bounce', 'failure_type': 'mail_bounce',
                              'failure_reason': (report.subject or '')[:250]})
            for address in recipients:
                self.env['nc.email.track']._nc_mark_failed(ids, address)
        return True


class NcMailMailboxAddresses(models.Model):
    _inherit = 'nc.mail.mailbox'

    @api.model
    @tools.ormcache()
    def _nc_address_map(self):
        """{address: [(mailbox id, company id)]} of every active mailbox (cached; cleared on any mailbox change)."""
        result = {}
        for box in self.sudo().search_read([('email', '!=', False)], ['email', 'company_id']):
            address = email_normalize(box['email'] or '')
            if address:
                result.setdefault(address, []).append((box['id'], box['company_id'][0] if box['company_id'] else 0))
        return {k: tuple(v) for k, v in result.items()}

    @api.model_create_multi
    def create(self, vals_list):
        boxes = super().create(vals_list)
        self.env.registry.clear_cache()
        return boxes

    def write(self, vals):
        if {'email', 'company_id', 'active'} & set(vals):
            result = super().write(vals)
            self.env.registry.clear_cache()
            return result
        return super().write(vals)

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache()
        return result


def _nc_bare(text):
    """Recipients as bare addresses: a display name ("SAINI S.R.L., Arcore" <x@y>) never reaches the row."""
    return ', '.join(email_split(text or ''))[:2000]


def _nc_create_one(Message, vals, what):
    """One backfill row in its own savepoint: a row that cannot be recorded is logged and skipped."""
    try:
        with Message.env.cr.savepoint():
            Message.create(vals)
    except Exception:  # noqa: BLE001 - backfill is best-effort per row, the cursor still advances
        _logger.warning('sent backfill: %s not indexed', what, exc_info=True)


class MailMailOutgoingIndex(models.Model):
    _inherit = 'mail.mail'

    def _nc_mailbox_for(self, address_map):
        self.ensure_one()
        boxes = address_map.get(email_normalize(self.email_from or '') or '')
        if not boxes:
            return False
        # The mailbox must belong to the company the e-mail was sent in (the record's company, else the
        # sender's ACTIVE company) or to no company: another company's mailbox never receives it.
        company = self.sudo().record_company_id or self.env.company
        match = [b for b, c in boxes if c in (company.id, 0)]
        if len(match) > 1:
            match = [b for b, c in boxes if c == company.id]
        return match[0] if len(match) == 1 else False   # ambiguous: never guessed

    def _nc_index_outgoing(self, failure_type=None, failure_reason=False):
        if self.env.context.get('nc_workspace_send'):
            return                                   # the composer writes its own row (message.py _nc_deliver)
        address_map = self.env['nc.mail.mailbox']._nc_address_map()
        if not address_map:
            return
        Message = self.env['nc.mail.message'].sudo()
        for mail in self.sudo():
            box_id = mail._nc_mailbox_for(address_map)
            if not box_id:
                continue
            known = Message.search([('mail_mail_id', '=', mail.id)], limit=1)
            if known:
                # a mail Odoo retries after a failure: the row follows the LAST attempt, never two rows
                if known.state == 'failed' and not failure_type and known.nc_origin != 'workspace':
                    known.write({'state': 'sent', 'failure_reason': False, 'date': fields.Datetime.now()})
                continue
            if (
                    mail.message_id and Message.search_count(
                        [('mailbox_id', '=', box_id), ('message_id', '=', mail.message_id),
                         ('direction', '=', 'out')], limit=1)):
                continue                                   # the composer's own row, or already recorded
            box = self.env['nc.mail.mailbox'].sudo().browse(box_id)
            campaign = 'mailing_id' in mail._fields and mail.mailing_id
            to = _nc_bare(mail.email_to) or _nc_bare(', '.join(p.email for p in mail.recipient_ids if p.email))
            if not to and not _nc_bare(mail.email_cc) and not failure_type:
                continue       # nobody to send to (a digest to a user with no e-mail): Odoo sends nothing, no error
            partner = mail.recipient_ids[:1]
            if not partner and mail.model == 'res.partner' and mail.res_id:
                partner = self.env['res.partner'].sudo().browse(mail.res_id).exists()
            if not partner and mail.model == 'mailing.contact' and mail.res_id:
                partner = self.env['mailing.contact'].sudo().browse(mail.res_id).exists().partner_id
            failed = bool(failure_type)
            Message.with_context(mail_create_nolog=True).create({
                'mailbox_id': box.id, 'direction': 'out', 'state': 'failed' if failed else 'sent',
                'folder_id': box._nc_folder('sent').id, 'nc_origin': 'campaign' if campaign else (
                    'chatter' if mail.model and mail.res_id else 'system'),
                'mailing_id': campaign.id if campaign else False,
                'subject': (mail.subject or '').replace('\r', ' ').replace('\n', ' ')[:500],
                'email_from': mail.email_from or '', 'email_to': (to or '')[:2000].replace('\n', ' '),
                'email_cc': _nc_bare(mail.email_cc) or False,
                'body_html': False if campaign else mail.body_html,
                'message_id': mail.message_id or False, 'thread_key': mail.message_id or False,
                'mail_mail_id': mail.id, 'date': fields.Datetime.now(), 'is_read': True,
                'partner_id': partner.id or False,
                'nc_res_model': mail.model or False, 'nc_res_id': mail.res_id or False,
                'failure_reason': (failure_reason or '')[:250] if failed else False,
                'attachment_ids': [(6, 0, mail.attachment_ids.ids)] if not campaign else False,
            })

    def _postprocess_sent_message(self, success_pids, success_emails, failure_reason=False, failure_type=None):
        # BEFORE super(): super() deletes an auto_delete mail
        try:
            with self.env.cr.savepoint():
                self._nc_index_outgoing(failure_type=failure_type, failure_reason=failure_reason)
        except Exception:  # noqa: BLE001 - recording a copy must never undo or block a send
            _logger.warning('mail workspace: could not record %s sent e-mail(s) in the Sent view', len(self),
                            exc_info=True)
        return super()._postprocess_sent_message(success_pids, success_emails, failure_reason=failure_reason,
                                                 failure_type=failure_type)


BACKFILL_PARAM = 'ncollection_mail_workspace.backfill_sent'
BACKFILL_BATCH = 500


class NcMailMessageBackfill(models.Model):
    _inherit = 'nc.mail.message'

    nc_duplicate = fields.Boolean('Provider copy of a recorded e-mail', index=True, readonly=True,
                                  help="A Sent-folder copy of an e-mail recorded here; kept, not listed.")

    @api.model
    def _cron_backfill_sent(self):
        """REQ-05-F: index e-mails sent BEFORE this release. Only records with a reliable identity are used:
        a Contact / mailing-contact e-mail (``mail.message`` with a Message-ID, sent from a mailbox address, with
        e-mail notifications) and a campaign trace (its own Message-ID, from a mailbox address). Nothing is
        invented: no delivery, open or click; the status is the notification's / trace's own. Resumable: the cursor
        (last id per stage) is a system parameter; each run handles at most one batch per stage; re-running adds
        nothing (Message-ID per mailbox). Provider copies already stored twice are marked ``nc_duplicate``."""
        ICP = self.env['ir.config_parameter'].sudo()
        raw = ICP.get_param(BACKFILL_PARAM) or 'chatter:0;campaign:0;dup:0'
        cursor = dict(part.split(':') for part in raw.split(';') if ':' in part)
        cursor = {k: int(v) for k, v in cursor.items() if v.lstrip('-').isdigit()}
        if {cursor.get(k) for k in ('chatter', 'campaign', 'dup')} == {-1}:
            return cursor                                  # finished: nothing to do, nothing written
        address_map = self.env['nc.mail.mailbox']._nc_address_map()
        if not address_map:
            return {}      # no mailbox yet: nothing marked done, a mailbox configured later still gets its backfill
        Message = self.sudo().with_context(mail_create_nolog=True)
        done = {}
        # ---- 3b. provider copies of our own rows stored before the dedup existed: the same Message-ID in the same
        # mailbox, in ANY folder (Sent, or the Inbox when the mailbox's own address was a recipient)
        last = cursor.get('dup', 0)
        # runs after stages 2 and 3 are complete, so it sees every row they add
        if last >= 0 and cursor.get('chatter', 0) == -1 and cursor.get('campaign', 0) == -1:
            rows = Message.search([('id', '>', last), ('direction', '=', 'in'),
                                   ('message_id', '!=', False), ('nc_duplicate', '=', False)],
                                  order='id', limit=BACKFILL_BATCH)
            for row in rows:
                ours = Message.search([('mailbox_id', '=', row.mailbox_id.id), ('direction', '=', 'out'),
                                       ('message_id', '=', row.message_id)], limit=1)
                if ours:
                    row.nc_duplicate = True
                    ours.nc_provider_copy = True
            cursor['dup'] = rows[-1].id if len(rows) == BACKFILL_BATCH else -1
            done['dup'] = len(rows)
        # ---- 2. Contact / mailing-contact e-mails
        last = cursor.get('chatter', 0)
        if last >= 0 and address_map:
            mails = self.env['mail.message'].sudo().search([
                ('id', '>', last), ('message_type', 'in', ('comment', 'email_outgoing')),
                ('model', 'in', ('res.partner', 'mailing.contact')), ('message_id', '!=', False),
                ('notification_ids.notification_type', '=', 'email')], order='id', limit=BACKFILL_BATCH)
            for mm in mails:
                boxes = address_map.get(email_normalize(mm.email_from or '') or '')
                company_id = mm.record_company_id.id
                if not boxes or len(boxes) != 1 or not company_id or boxes[0][1] not in (company_id, 0):
                    continue          # unknown / shared address, or another company's mailbox: never guessed
                box_id = boxes[0][0]
                if Message.search_count([('mailbox_id', '=', box_id), ('direction', '=', 'out'),
                                         ('message_id', '=', mm.message_id)], limit=1):
                    continue
                notifs = mm.notification_ids.filtered(lambda n: n.notification_type == 'email')
                statuses = set(notifs.mapped('notification_status'))
                if statuses <= {'ready', 'process', 'pending', 'canceled'}:
                    continue                                   # never handed to a server: not a sent e-mail
                box = self.env['nc.mail.mailbox'].sudo().browse(box_id)
                partners = notifs.res_partner_id
                vals = {
                    'mailbox_id': box_id, 'direction': 'out',
                    'state': 'sent' if statuses & {'sent', 'bounce'} else 'failed',
                    'folder_id': box._nc_folder('sent').id, 'nc_origin': 'chatter',
                    'subject': (mm.subject or mm.record_name or '').replace('\n', ' ')[:500],
                    'email_from': mm.email_from or '',
                    'email_to': _nc_bare(', '.join(p.email for p in partners if p.email)),
                    'body_html': mm.body, 'message_id': mm.message_id, 'thread_key': mm.message_id,
                    'date': mm.date, 'is_read': True, 'partner_id': partners[:1].id or False,
                    'nc_res_model': mm.model, 'nc_res_id': mm.res_id,
                    'nc_bounced': 'bounce' in statuses,
                    'attachment_ids': [(6, 0, mm.attachment_ids.ids)],
                }
                _nc_create_one(Message, vals, 'message %s' % mm.id)
            cursor['chatter'] = mails[-1].id if len(mails) == BACKFILL_BATCH else -1
            done['chatter'] = len(mails)
        elif last >= 0:
            cursor['chatter'] = -1
        # ---- 3. campaign traces
        last = cursor.get('campaign', 0)
        if last >= 0 and address_map and 'mailing.trace' in self.env:
            traces = self.env['mailing.trace'].sudo().search([
                ('id', '>', last), ('trace_type', '=', 'mail'), ('is_test_trace', '=', False),
                ('message_id', '!=', False),
                ('trace_status', 'in', ('sent', 'open', 'reply', 'bounce', 'pending', 'error'))],
                order='id', limit=BACKFILL_BATCH)
            for trace in traces:
                mailing = trace.mass_mailing_id
                boxes = address_map.get(email_normalize(mailing.email_from or '') or '')
                if not boxes or len(boxes) != 1:
                    continue
                box_id = boxes[0][0]
                if Message.search_count([('mailbox_id', '=', box_id), ('direction', '=', 'out'),
                                         ('message_id', '=', trace.message_id)], limit=1):
                    continue
                box = self.env['nc.mail.mailbox'].sudo().browse(box_id)
                partner = trace.model == 'res.partner' and self.env['res.partner'].sudo().browse(trace.res_id).exists()
                if not partner and trace.model == 'mailing.contact':
                    partner = self.env['mailing.contact'].sudo().browse(trace.res_id).exists().partner_id
                vals = {
                    'mailbox_id': box_id, 'direction': 'out',
                    'state': 'failed' if trace.trace_status == 'error' else 'sent',
                    'folder_id': box._nc_folder('sent').id, 'nc_origin': 'campaign', 'mailing_id': mailing.id,
                    'subject': (mailing.subject or '').replace('\n', ' ')[:500], 'email_from': mailing.email_from,
                    'email_to': _nc_bare(trace.email), 'message_id': trace.message_id, 'thread_key': trace.message_id,
                    'date': trace.sent_datetime or trace.create_date, 'is_read': True,
                    'partner_id': partner.id if partner else False,
                    'nc_res_model': trace.model or False, 'nc_res_id': trace.res_id or False,
                    'nc_bounced': trace.trace_status == 'bounce',
                }
                _nc_create_one(Message, vals, 'trace %s' % trace.id)
            cursor['campaign'] = traces[-1].id if len(traces) == BACKFILL_BATCH else -1
            done['campaign'] = len(traces)
        elif last >= 0:
            cursor['campaign'] = -1
        ICP.set_param(BACKFILL_PARAM, ';'.join('%s:%s' % kv for kv in sorted(cursor.items())))
        _logger.info('mail workspace: Sent-view backfill %s, cursor %s', done, cursor)
        # Never switch the cron off from inside its own run: Odoo 19 locks a running cron row ("Record cannot be
        # modified right now") and the whole run rolled back, so the last batch never committed (measured in
        # production on 88405279). A finished backfill is a cheap no-op instead (early return above).
        return cursor
