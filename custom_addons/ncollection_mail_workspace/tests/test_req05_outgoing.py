"""REQ-05 (after e3c808bb): one Sent view and one outgoing history for every way an e-mail leaves, statistics that
never invent a delivery / open / click, and proven bounces only. Non-relaying: Odoo's own mail gateway mock."""
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.addons.mail.tests.common import MailCommon

from odoo.addons.ncollection_mail_workspace.models.classify import (
    classify, delivery_failure, returned_message_ids)

DSN = ("From: MAILER-DAEMON@example.com\r\nTo: sales@nc5.test\r\nSubject: Undelivered Mail\r\n"
       "Date: Mon, 07 Dec 2026 10:00:00 +0000\r\nMessage-ID: <dsn%(n)s@example.com>\r\nMIME-Version: 1.0\r\n"
       "Content-Type: multipart/report; report-type=delivery-status; boundary=BND\r\n\r\n"
       "--BND\r\nContent-Type: text/plain\r\n\r\nreport\r\n"
       "--BND\r\nContent-Type: message/delivery-status\r\n\r\nReporting-MTA: dns; example.com\r\n\r\n"
       "Final-Recipient: rfc822; %(rcpt)s\r\nAction: %(action)s\r\nStatus: %(status)s\r\n\r\n"
       "--BND\r\nContent-Type: text/rfc822-headers\r\n\r\nMessage-ID: %(orig)s\r\nSubject: x\r\n\r\n--BND--\r\n")


def raw(subject, msgid, sender='sales@nc5.test', to='client5@example.com', in_reply_to=None, extra=''):
    head = 'From: %s\r\nTo: %s\r\nSubject: %s\r\nDate: Mon, 07 Dec 2026 10:00:00 +0000\r\n' % (sender, to, subject)
    if msgid:
        head += 'Message-ID: %s\r\n' % msgid
    if in_reply_to:
        head += 'In-Reply-To: %s\r\nReferences: %s\r\n' % (in_reply_to, in_reply_to)
    return (head + extra + 'Content-Type: text/plain\r\n\r\nbody\r\n').encode()


@tagged('post_install', '-at_install', 'nc_mail_workspace')
class TestReq05Outgoing(MailCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        group = cls.env.ref('ncollection_mail_workspace.group_mail_workspace_user')
        mkt = cls.env.ref('mass_mailing.group_mass_mailing_user')
        base = cls.env.ref('base.group_user')
        cls.member = cls.env['res.users'].create({
            'name': 'Req05 Member', 'login': 'req05_member', 'email': 'member5@nc5.test',
            'group_ids': [Command.set([base.id, group.id, mkt.id])]})
        cls.stranger = cls.env['res.users'].create({
            'name': 'Req05 Stranger', 'login': 'req05_stranger', 'email': 'stranger5@nc5.test',
            'group_ids': [Command.set([base.id, group.id, mkt.id])]})
        cls.smtp = cls.env['ir.mail_server'].create({'name': 'Req05 sink', 'smtp_host': 'smtp.nc5.test'})
        cls.box = cls.env['nc.mail.mailbox'].create({
            'name': 'Sales5', 'email': 'sales@nc5.test', 'user_ids': [Command.set(cls.member.ids)],
            'mail_server_id': cls.smtp.id})
        cls.box._nc_ensure_local_folders()
        cls.client = cls.env['res.partner'].create({'name': 'Client5', 'email': 'client5@example.com'})
        cls.Msg = cls.env['nc.mail.message']

    def _post(self, subject):
        return self.client.with_user(self.user_admin).message_post(
            body='<p>%s</p>' % subject, subject=subject, message_type='comment', subtype_xmlid='mail.mt_comment',
            partner_ids=self.client.ids, email_from='Sales <sales@nc5.test>')

    def _rows(self, **kw):
        return self.Msg.search([('mailbox_id', '=', self.box.id)] + [(k, '=', v) for k, v in kw.items()])

    # ------------------------------------------------------------------ pure functions
    def test_delivery_failure_evidence(self):
        import email
        import email.policy

        def report(n, action, status):
            text = DSN % dict(n=n, rcpt='a@example.com', action=action, status=status, orig='<o1@x>')
            return email.message_from_bytes(text.encode(), policy=email.policy.SMTP)
        hard, soft = report(1, 'failed', '5.1.1'), report(2, 'delayed', '4.4.1')
        self.assertEqual(delivery_failure(hard), (True, ['a@example.com']))
        self.assertEqual(delivery_failure(soft)[0], False)
        self.assertEqual(returned_message_ids(hard), ['<o1@x>'])
        self.assertEqual(delivery_failure(None), (False, []))
        # the subject never decides; a reply with "Re:" but no thread is new mail
        self.assertEqual(classify(sender='c@example.com', own_addresses={'sales@nc5.test'}, folder_kind='inbox',
                                  has_parent=False, in_reply_to='', references=''), 'new')

    # ------------------------------------------------------------------ B: Contact e-mail -> one Sent row, dedup
    def test_contact_email_indexed_once_and_provider_copy_deduplicated(self):
        with self.mock_mail_gateway():
            self._post('REQ05 contact mail')
        row = self._rows(subject='REQ05 contact mail', direction='out')
        self.assertEqual(len(row), 1)
        self.assertEqual((row.nc_origin, row.state, row.folder_kind, row.partner_id),
                         ('chatter', 'sent', 'sent', self.client))
        self.assertTrue(row.message_id)
        sent = self.box._nc_folder('sent')
        for uid in (1, 2):                                       # the provider copy, synced twice
            self.box._nc_store(sent, uid, raw('REQ05 contact mail', row.message_id), [])
        self.assertEqual(len(self._rows(message_id=row.message_id)), 1)
        self.assertTrue(row.nc_provider_copy)
        # a provider copy with no Message-ID that matches nothing is its own row, never merged on a guess
        self.box._nc_store(sent, 3, raw('Written in Outlook', None, to='someone@example.com'), [])
        self.assertEqual(len(self._rows(subject='Written in Outlook')), 1)
        # with no Message-ID but everything else equal (subject, recipients, time): the same logical e-mail
        row.write({'date': '2026-12-07 10:02:00', 'nc_provider_copy': False})   # as if no copy had arrived yet
        self.box._nc_store(sent, 4, raw('REQ05 contact mail', None, to='client5@example.com'), [])
        self.assertEqual(len(self._rows(subject='REQ05 contact mail')), 1)

    def test_composer_one_row_and_contact_activity_once(self):
        chatter = [('model', '=', 'res.partner'), ('res_id', '=', self.client.id)]
        before = self.env['mail.message'].search_count(chatter)
        draft = self.Msg.with_user(self.member).create({
            'mailbox_id': self.box.id, 'email_to': 'client5@example.com', 'subject': 'REQ05 composer',
            'body_html': '<p>x</p>'})
        with self.mock_mail_gateway():
            draft.action_send()
        self.assertEqual(len(self._rows(subject='REQ05 composer', direction='out')), 1)
        self.assertEqual(draft.nc_origin, 'workspace')
        after = self.env['mail.message'].search_count(chatter)
        self.assertEqual(after - before, 1)

    def test_email_status_of_the_last_email(self):
        """Mailing List Contacts, Email Status: a composer e-mail is tracked, a reply read from the mailbox marks what
        it answers (individual and campaign), a proven bounce is "not delivered"."""
        contact = self.env['mailing.contact'].create({'name': 'Client5', 'email': 'client5@example.com'})

        def state():
            contact.invalidate_recordset()
            return contact.nc_email_state
        draft = self.Msg.with_user(self.member).create({
            'mailbox_id': self.box.id, 'email_to': 'client5@example.com', 'subject': 'Status composer',
            'body_html': '<p>x</p>'})
        with self.mock_mail_gateway():
            draft.action_send()
            self.assertIn('/mail/track/nc/', str(self._mails[0]['body']))
        self.assertNotIn('/mail/track/', str(draft.body_html))           # our own Sent copy carries no picture
        self.assertEqual(state(), 'unread')
        inbox = self.box._nc_folder('inbox')
        self.box._nc_store(inbox, 11, raw('Re: Status composer', '<r11@example.com>', sender='client5@example.com',
                                          to='sales@nc5.test', in_reply_to=draft.message_id), [])
        self.assertEqual(state(), 'replied')
        mailing = self.env['mailing.mailing'].create({
            'name': 'C', 'subject': 'C', 'mailing_model_id': self.env['ir.model']._get('mailing.contact').id})
        trace = self.env['mailing.trace'].create({
            'mass_mailing_id': mailing.id, 'model': 'mailing.contact', 'res_id': contact.id, 'trace_status': 'sent',
            'email': 'client5@example.com', 'message_id': '<camp5@nc5.test>', 'sent_datetime': '2030-01-01 10:00:00'})
        self.assertEqual(state(), 'unread')
        for uid, sender in ((12, 'someone.else@example.com'), (13, 'client5@example.com')):
            self.box._nc_store(inbox, uid, raw('Re: C', '<r%s@example.com>' % uid, sender=sender, to='sales@nc5.test',
                                               in_reply_to='<camp5@nc5.test>'), [])
            self.assertEqual(trace.trace_status, 'reply' if uid == 13 else 'sent')
        self.assertEqual(state(), 'replied')
        with self.mock_mail_gateway():
            self._post('Status bounced')
        row = self._rows(subject='Status bounced', direction='out')
        track = self.env['nc.email.track'].search([('message_id', '=', row.message_id)])
        track.sent_datetime = '2031-01-01 10:00:00'
        self.assertEqual(state(), 'unread')
        self.box._nc_store(inbox, 14, (DSN % dict(n=14, rcpt='client5@example.com', action='failed', status='5.1.1',
                                                  orig=row.message_id)).encode(), [])
        self.assertEqual(state(), 'failed')

    def test_smtp_failure_is_never_sent_and_retry_updates_the_same_row(self):
        with self.mock_mail_gateway(), patch.object(type(self.env['ir.mail_server']), '_connect__',
                                                    side_effect=OSError('refused')):
            self._post('REQ05 failing')
        row = self._rows(subject='REQ05 failing', direction='out')
        self.assertEqual((len(row), row.state), (1, 'failed'))
        mail = self.env['mail.mail'].search([('subject', '=', 'REQ05 failing')])
        self.assertEqual(mail.state, 'exception')
        with self.mock_mail_gateway():
            mail.mark_outgoing()
            mail.send(raise_exception=False)
        self.assertEqual((len(self._rows(subject='REQ05 failing', direction='out')), row.state), (1, 'sent'))

    def test_shared_address_between_companies_is_never_guessed(self):
        other = self.env['res.company'].create({'name': 'Req05 Other Co'})
        self.env['nc.mail.mailbox'].create({'name': 'Twin', 'email': 'twin@nc5.test', 'company_id': other.id})
        self.env['nc.mail.mailbox'].create({'name': 'Twin2', 'email': 'twin@nc5.test',
                                            'company_id': self.env.company.id})
        partner = self.env['res.partner'].create({'name': 'X', 'email': 'x5@example.com', 'company_id': False})
        with self.mock_mail_gateway():
            partner.message_post(body='<p>x</p>', subject='REQ05 twin', message_type='comment',
                                 subtype_xmlid='mail.mt_comment', partner_ids=partner.ids, email_from='twin@nc5.test')
        # the address is used by two companies: the e-mail goes to the mailbox of the SENDER's company, never the other
        row = self.Msg.search([('subject', '=', 'REQ05 twin')])
        self.assertEqual(len(row), 1)
        self.assertEqual(row.mailbox_id.company_id, self.env.company)

    # ------------------------------------------------------------------ E: bounce evidence
    def test_hard_bounce_marks_campaign_trace_soft_does_not(self):
        contacts = self.env['mailing.contact'].create([{'name': 'C%s' % i, 'email': 'camp%s@example.com' % i}
                                                       for i in range(3)])
        mlist = self.env['mailing.list'].create({'name': 'Req05 list', 'contact_ids': [Command.set(contacts.ids)]})
        mailing = self.env['mailing.mailing'].create({
            'subject': 'REQ05 campaign', 'body_html': '<p>c</p>', 'email_from': 'sales@nc5.test',
            'mailing_model_id': self.env['ir.model']._get('mailing.list').id,
            'contact_list_ids': [Command.set(mlist.ids)]})
        with self.mock_mail_gateway(), patch.object(self.env.cr, 'commit', lambda: None):
            mailing.action_send_mail()
        rows = self.Msg.search([('mailing_id', '=', mailing.id)])
        self.assertEqual(len(rows), 3)
        self.assertEqual(set(rows.mapped('nc_origin')), {'campaign'})
        self.assertFalse(any(rows.mapped('body_html')))
        first, second = rows[0], rows[1]
        inbox = self.box._nc_folder('inbox')
        self.box._nc_store(inbox, 10, (DSN % dict(n=10, rcpt=first.email_to, action='failed', status='5.1.1',
                                                  orig=first.message_id)).encode(), [])
        trace = self.env['mailing.trace'].search([('message_id', '=', first.message_id)])
        self.assertEqual(trace.trace_status, 'bounce')
        self.assertTrue(first.nc_bounced)
        self.box._nc_store(inbox, 11, (DSN % dict(n=11, rcpt=second.email_to, action='delayed', status='4.4.1',
                                                  orig=second.message_id)).encode(), [])
        self.assertFalse(second.nc_bounced)
        self.assertNotEqual(self.env['mailing.trace'].search([('message_id', '=', second.message_id)]).trace_status,
                            'bounce')
        kinds = self.Msg.search([('subject', '=', 'Undelivered Mail')]).mapped('nc_kind')
        self.assertEqual(set(kinds), {'bounce'})
        # Review MEDIUM: a "report" written by an ordinary sender proves nothing, even with 5.1.1 and the right id.
        third = rows[2]
        forged = (DSN % dict(n=12, rcpt=third.email_to, action='failed', status='5.1.1', orig=third.message_id))
        forged = forged.replace('From: MAILER-DAEMON@example.com', 'From: someone@example.com', 1)
        self.box._nc_store(inbox, 12, forged.encode(), [])
        self.assertFalse(third.nc_bounced)
        self.assertNotEqual(self.env['mailing.trace'].search([('message_id', '=', third.message_id)]).trace_status,
                            'bounce')

    def test_another_companys_mailbox_never_receives_the_mail(self):
        other = self.env['res.company'].create({'name': 'REQ05 other company'})
        self.box.sudo().company_id = other
        before = self.Msg.search_count([('mailbox_id', '=', self.box.id)])
        with self.mock_mail_gateway():
            self._post('REQ05 sent in the main company')
        self.assertEqual(self.Msg.search_count([('mailbox_id', '=', self.box.id)]), before)

    # ------------------------------------------------------------------ C: statistics
    def test_statistics_sources_never_invent_tracking(self):
        with self.mock_mail_gateway():
            self._post('REQ05 stats individual')
            draft = self.Msg.with_user(self.member).create({
                'mailbox_id': self.box.id, 'email_to': 'a5@example.com, b5@example.com', 'subject': 'REQ05 stats ws',
                'body_html': '<p>x</p>'})
            draft.action_send()
        D = self.env['ncollection.marketing.dashboard']

        def kpis(user, **kw):
            return D.with_user(user).nc_dashboard_data(dict({'period': 'today'}, **kw))['kpis']

        ind = kpis(self.member, email_source='individual')
        self.assertEqual(ind['sent'], 2)                                 # 1 Contact e-mail + 1 composer e-mail
        self.assertEqual((ind['delivered'], ind['opened'], ind['open_unknown']), (2, 0, 1))
        for key in ('clicked', 'click_rate'):
            self.assertIsNone(ind[key], key)                             # nothing can be recorded: never 0
        camp, allk = kpis(self.member, email_source='campaign'), kpis(self.member)
        self.assertEqual(allk['sent'], camp['sent'] + ind['sent'])
        self.assertEqual((allk['campaign_sent'], allk['individual_sent']), (camp['sent'], ind['sent']))
        # mailbox permission: a user who is not a member does not count the composer e-mails
        # (the Contact e-mail is the company's record, not a mailbox's: every marketing user counts it)
        self.assertEqual(kpis(self.stranger, email_source='individual')['sent'], 1)
        # a campaign-only filter leaves no individual e-mail in scope
        self.assertEqual(kpis(self.member, state='done')['individual_sent'], 0)

    def test_the_figures_are_the_sent_folder(self):
        """Contact e-mail, composer e-mail, another application's e-mail and one written in an outside program: each is
        counted once, listed once, and opens with its content and its status."""
        with self.mock_mail_gateway():
            self._post('SF contact')
            draft = self.Msg.with_user(self.member).create({
                'mailbox_id': self.box.id, 'email_to': 'Aa <a5@example.com>', 'subject': 'SF composer',
                'body_html': '<p>From the composer</p>'})
            draft.action_send()
            self.env['mail.mail'].create({
                'subject': 'SF invoice', 'body_html': '<p>Invoice</p>', 'email_from': 'Sales <sales@nc5.test>',
                'email_to': 'client5@example.com', 'model': 'res.users', 'res_id': self.env.uid}).send()
        sent = self.box._nc_folder('sent')
        outside, copy = self.Msg.sudo().create([{
            'mailbox_id': self.box.id, 'direction': 'in', 'state': 'received', 'folder_id': sent.id,
            'subject': subject,
            'email_from': 'sales@nc5.test', 'email_to': 'C5 <client5@example.com>', 'body_html': '<p>Outside</p>',
            'message_id': msgid} for subject, msgid in (('SF outside', '<sf-out@x>'), ('SF copy', draft.message_id))])
        copy.nc_duplicate = True
        D = self.env['ncollection.marketing.dashboard']
        rows = D.with_user(self.member).nc_sent_emails({'period': 'today'}, search='SF ')
        found = {r['subject']: r for r in rows['rows']}
        self.assertEqual((rows['total'], set(found)), (4, {'SF contact', 'SF composer', 'SF invoice', 'SF outside'}))
        folder = self.Msg.with_user(self.member).nc_list(kind='sent', search='SF ')
        self.assertEqual({r['subject'] for r in folder['rows']}, set(found))
        self.assertEqual({k: v['state'] for k, v in found.items()},
                         {'SF contact': 'unread', 'SF composer': 'unread', 'SF invoice': 'sent', 'SF outside': 'sent'})
        for subject, text in (('SF contact', 'SF contact'), ('SF composer', 'From the composer'),
                              ('SF invoice', 'Invoice'), ('SF outside', 'Outside')):
            email = D.with_user(self.member).nc_sent_email(found[subject]['key'])
            self.assertIn(text, email['body'])
            self.assertEqual(email['recipients'][0]['state'], found[subject]['state'])
        # someone else's mailbox: neither listed nor opened by its key
        other = D.with_user(self.stranger)
        self.assertEqual({r['subject'] for r in other.nc_sent_emails({'period': 'today'}, search='SF ')['rows']},
                         {'SF contact'})
        with self.assertRaises(AccessError):
            other.nc_sent_email('w:%d' % outside.id)

    def test_an_email_without_a_recipient_was_never_sent(self):
        """Odoo's digest to a user with no e-mail address: nothing leaves, so nothing is recorded or counted."""
        with self.mock_mail_gateway():
            self.env['mail.mail'].create({'subject': 'NR digest', 'body_html': '<p>x</p>', 'email_to': '',
                                          'email_from': 'Sales <sales@nc5.test>'}).send()
        self.assertFalse(self._rows(subject='NR digest'))
        old = self.Msg.sudo().create({
            'mailbox_id': self.box.id, 'direction': 'out', 'state': 'sent',
            'folder_id': self.box._nc_folder('sent').id, 'subject': 'NR recorded before',
            'email_from': 'sales@nc5.test', 'message_id': '<nr-old@x>'})
        Msg, D = self.Msg.with_user(self.member), self.env['ncollection.marketing.dashboard'].with_user(self.member)
        for total in (0, 1):
            self.assertEqual(len(Msg.nc_list(kind='sent', search='NR ')['rows']), total)
            self.assertEqual(D.nc_sent_emails({'period': 'today'}, search='NR ')['total'], total)
            old.email_to = 'someone5@example.com'

    def test_the_sent_folder_shows_the_status_under_the_email(self):
        with self.mock_mail_gateway():
            self._post('SF status')
        row = self._rows(subject='SF status')
        read = row.with_user(self.member).nc_read_message
        self.assertEqual([r['state'] for r in read()['thread'][0]['recipients']], ['unread'])
        self.env['nc.email.track'].search([('message_id', '=', row.message_id)])._nc_set_opened()
        self.assertEqual([r['state'] for r in read()['thread'][0]['recipients']], ['read'])
        inbound = self.Msg.sudo().create({
            'mailbox_id': self.box.id, 'direction': 'in', 'state': 'received', 'message_id': '<sf-in@x>',
            'folder_id': self.box._nc_folder('inbox').id, 'subject': 'SF in', 'email_from': 'client5@example.com'})
        self.assertEqual(inbound.with_user(self.member).nc_read_message()['thread'][0]['recipients'], [])

    def test_a_campaign_email_of_the_sent_folder_has_its_content(self):
        contact = self.env['mailing.contact'].create({'name': 'Sf Camp', 'email': 'sfcamp@example.com'})
        mailing = self.env['mailing.mailing'].create({
            'subject': 'SF campaign', 'email_from': 'sales@nc5.test',
            'body_html': '<p>Dear <t t-out="object.name"/></p>',
            'mailing_model_id': self.env['ir.model']._get('mailing.contact').id,
            'mailing_domain': repr([('id', '=', contact.id)])})
        with self.mock_mail_gateway():
            mailing.action_send_mail()
        row = self._rows(subject='SF campaign')
        self.assertFalse(row.body_html)
        shown = row.with_user(self.member).nc_read_message()['thread'][0]
        self.assertIn('Dear Sf Camp', shown['body'])
        self.assertEqual([r['state'] for r in shown['recipients']], ['unread'])

    def test_a_display_name_with_a_comma_is_indexed_and_backfilled(self):
        # measured on the Fresh Origin copy: "SAINI S.R.L., Arcore" <x@y> stopped the whole backfill run
        odd = self.env['res.partner'].create({'name': 'SAINI S.R.L., Arcore', 'email': 'saini5@example.com'})
        with self.mock_mail_gateway():
            message = odd.with_user(self.user_admin).message_post(
                body='<p>odd</p>', subject='REQ05 odd name', message_type='comment',
                subtype_xmlid='mail.mt_comment', partner_ids=odd.ids, email_from='Sales <sales@nc5.test>')
        row = self._rows(subject='REQ05 odd name')
        self.assertEqual((len(row), row.email_to), (1, 'saini5@example.com'))
        row.unlink()
        self.env['ir.config_parameter'].sudo().set_param('ncollection_mail_workspace.backfill_sent', '')
        self.Msg._cron_backfill_sent()
        row = self._rows(subject='REQ05 odd name')
        self.assertEqual((len(row), row.message_id, row.email_to), (1, message.message_id, 'saini5@example.com'))

    def test_an_inbox_copy_of_our_own_email_is_the_same_email(self):
        # measured on Fresh Origin: the mailbox's own address was a recipient, so its Inbox got a copy of each
        # Contact e-mail (same Message-ID). It is noted on our row, never listed a second time.
        with self.mock_mail_gateway():
            self._post('REQ05 inbox copy')
        row = self._rows(subject='REQ05 inbox copy', direction='out')
        self.assertEqual((len(row), row.nc_kind), (1, 'outgoing'))
        copy = raw('REQ05 inbox copy', row.message_id, sender='Sales <sales@nc5.test>', to='sales@nc5.test')
        self.box._nc_store(self.box._nc_folder('inbox'), 31, copy, [])
        self.assertEqual(len(self._rows(subject='REQ05 inbox copy')), 1)
        self.assertTrue(row.nc_provider_copy)
        # stored before this release (no dedup then): the backfill marks it, keeps it, and it leaves the list
        old = self.Msg.create({'mailbox_id': self.box.id, 'direction': 'in', 'state': 'received',
                               'folder_id': self.box._nc_folder('inbox').id, 'message_id': row.message_id,
                               'subject': 'REQ05 inbox copy'})
        self.env['ir.config_parameter'].sudo().set_param('ncollection_mail_workspace.backfill_sent', '')
        for _i in range(3):
            self.Msg._cron_backfill_sent()
        self.assertTrue(old.exists() and old.nc_duplicate)

    def test_backfill_never_writes_its_own_running_cron(self):
        # production 88405279: switching the cron off inside its run raised "This cron task is currently being
        # executed" and rolled the last batch back every 15 minutes. Finishing must not touch ir.cron at all.
        from odoo.exceptions import UserError

        def locked(*args, **kwargs):
            raise UserError('Record cannot be modified right now: This cron task is currently being executed')
        self.env['ir.config_parameter'].sudo().set_param('ncollection_mail_workspace.backfill_sent', '')
        with patch.object(type(self.env['ir.cron']), 'write', locked):
            for _i in range(4):
                cursor = self.Msg._cron_backfill_sent()
        self.assertEqual({cursor[k] for k in ('chatter', 'campaign', 'dup')}, {-1})
        self.assertEqual(self.Msg._cron_backfill_sent(), cursor)        # finished: a no-op

    # ------------------------------------------------------------------ F: backfill
    def test_backfill_is_reliable_bounded_and_idempotent(self):
        with self.mock_mail_gateway():
            message = self._post('REQ05 historical')
        self._rows(subject='REQ05 historical').unlink()                # as before this release
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('ncollection_mail_workspace.backfill_sent', '')
        self.Msg._cron_backfill_sent()
        row = self._rows(subject='REQ05 historical')
        self.assertEqual(len(row), 1)
        self.assertEqual((row.message_id, row.nc_origin, row.state), (message.message_id, 'chatter', 'sent'))
        for _i in range(3):
            self.Msg._cron_backfill_sent()
        ICP.set_param('ncollection_mail_workspace.backfill_sent', '')
        self.Msg._cron_backfill_sent()
        self.assertEqual(len(self._rows(subject='REQ05 historical')), 1)
        # an old provider copy of it, stored before the dedup, is hidden from the list (kept, not deleted)
        copy = self.Msg.create({'mailbox_id': self.box.id, 'direction': 'in', 'state': 'received',
                                'folder_id': self.box._nc_folder('sent').id, 'message_id': message.message_id,
                                'subject': 'REQ05 historical'})
        ICP.set_param('ncollection_mail_workspace.backfill_sent', 'chatter:-1;campaign:-1;dup:0')
        self.Msg._cron_backfill_sent()
        self.assertTrue(copy.nc_duplicate)
        self.assertTrue(copy.exists())
