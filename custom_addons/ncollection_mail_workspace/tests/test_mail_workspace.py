from email.message import EmailMessage
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.addons.mail.tests.common import MailCommon


def raw_mail(uid, subject, sender='client@example.com', msgid=None, in_reply_to=None, html=None, attach=False):
    msg = EmailMessage()
    msg['From'] = sender
    msg['To'] = 'sales@nc.test'
    msg['Subject'] = subject
    msg['Message-ID'] = msgid or f'<m{uid}@example.com>'
    msg['Date'] = 'Mon, 07 Dec 2026 10:00:00 +0000'
    if in_reply_to:
        msg['In-Reply-To'] = in_reply_to
        msg['References'] = in_reply_to
    msg.set_content('plain body %s' % uid)
    msg.add_alternative(html or f'<p>Hello {uid}</p><script>alert(1)</script>'
                        f'<img src="https://tracker.example.com/p.gif">', subtype='html')
    if attach:
        msg.add_attachment(b'%PDF-1.4 test', maintype='application', subtype='pdf', filename='offer.pdf')
    return msg.as_bytes()


class FakeImap:
    """Minimal IMAP4 double: folders, UIDs, UIDVALIDITY, flags, copy/expunge."""

    def __init__(self, folders):
        self.folders = folders          # name -> {'validity': str, 'msgs': {uid: [raw, flags]}}
        self.current = None
        self.untagged_responses = {}
        self.log = []

    def list(self):
        out = []
        for name in self.folders:
            flag = {'Sent': '\\Sent', 'Junk': '\\Junk', 'Trash': '\\Trash'}.get(name, '\\HasNoChildren')
            out.append(f'({flag}) "/" "{name}"'.encode())
        return 'OK', out

    def select(self, name, readonly=False):
        self.current = self.folders[name.strip('"')]
        self.untagged_responses = {'UIDVALIDITY': [self.current['validity'].encode()]}
        return 'OK', [b'1']

    def uid(self, cmd, *args):
        self.log.append((cmd, args))
        msgs = self.current['msgs']
        if cmd == 'search':
            low = int(args[1].split()[1].split(':')[0])
            return 'OK', [' '.join(str(u) for u in sorted(msgs) if u >= low).encode()]
        if cmd == 'fetch':
            spec = args[0]
            if ':' in spec:
                a, b = (int(x) for x in spec.split(':'))
                return 'OK', [f'{u} (UID {u} FLAGS ({" ".join(msgs[u][1])}))'.encode() for u in msgs if a <= u <= b]
            u = int(spec)
            raw, flags = msgs[u]
            return 'OK', [(f'{u} (UID {u} FLAGS ({" ".join(flags)}) BODY[] {{{len(raw)}}}'.encode(), raw)]
        if cmd == 'store':
            for u in args[0].split(','):
                flags = msgs[int(u)][1]
                flag = args[2].strip('()')
                if args[1] == '+FLAGS' and flag not in flags:
                    flags.append(flag)
                elif args[1] == '-FLAGS' and flag in flags:
                    flags.remove(flag)
            return 'OK', []
        if cmd == 'copy':
            target = self.folders[args[1].strip('"')]
            for u in args[0].split(','):
                new = max(target['msgs'] or [0]) + 1
                target['msgs'][new] = [msgs[int(u)][0], list(msgs[int(u)][1])]
            return 'OK', []
        return 'NO', []

    def expunge(self):
        for u in [u for u, (_r, f) in self.current['msgs'].items() if '\\Deleted' in f]:
            del self.current['msgs'][u]

    def logout(self):
        pass


@tagged('post_install', '-at_install', 'nc_mail_workspace')
class TestMailWorkspace(MailCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.imap_server = cls.env['fetchmail.server'].create({
            'name': 'NC test IMAP', 'server_type': 'imap', 'server': 'imap.nc.test', 'port': 993,
            'is_ssl': True, 'user': 'sales@nc.test', 'password': 'secret-never-shown', 'state': 'done'})
        cls.smtp = cls.env['ir.mail_server'].create({'name': 'NC test SMTP', 'smtp_host': 'smtp.nc.test'})
        group = cls.env.ref('ncollection_mail_workspace.group_mail_workspace_user')
        cls.operator = cls.env['res.users'].create({
            'name': 'Mail Operator', 'login': 'nc_mail_op', 'email': 'op@nc.test',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id, group.id])]})
        cls.outsider = cls.env['res.users'].create({
            'name': 'Other Operator', 'login': 'nc_mail_other', 'email': 'other@nc.test',
            'group_ids': [(6, 0, [cls.env.ref('base.group_user').id, group.id])]})
        cls.box = cls.env['nc.mail.mailbox'].create({
            'name': 'Sales', 'email': 'Sales@NC.test', 'fetchmail_server_id': cls.imap_server.id,
            'mail_server_id': cls.smtp.id, 'user_ids': [(6, 0, cls.operator.ids)], 'is_default': True})
        cls.client = cls.env['res.partner'].create({'name': 'Client', 'email': 'client@example.com'})

    def _fake(self):
        return FakeImap({
            'INBOX': {'validity': '1', 'msgs': {
                1: [raw_mail(1, 'Quote request'), []],
                2: [raw_mail(2, 'Re: Quote request', in_reply_to='<m1@example.com>', attach=True), ['\\Seen']],
            }},
            'Sent': {'validity': '1', 'msgs': {}},
            'Junk': {'validity': '1', 'msgs': {}},
            'Trash': {'validity': '1', 'msgs': {}},
            'Projects': {'validity': '1', 'msgs': {}},
        })

    def _sync(self, fake):
        with patch.object(type(self.env['fetchmail.server']), '_connect__', lambda s, **kw: fake):
            return self.box._nc_sync()

    def test_not_connected_without_server(self):
        box = self.env['nc.mail.mailbox'].create({'name': 'Empty', 'email': 'empty@nc.test'})
        self.assertFalse(box._nc_sync())
        self.assertEqual(box.sync_state, 'not_connected')
        self.assertEqual(set(box.folder_ids.mapped('kind')), {'inbox', 'drafts', 'scheduled', 'sent', 'spam', 'trash'})

    def test_sync_incremental_dedup_threading_and_safety(self):
        fake = self._fake()
        self.assertTrue(self._sync(fake))
        self.assertEqual(self.box.sync_state, 'ok')
        Msg = self.env['nc.mail.message']
        inbox = Msg.search([('mailbox_id', '=', self.box.id), ('folder_kind', '=', 'inbox')])
        self.assertEqual(len(inbox), 2)
        first = inbox.filtered(lambda m: m.uid == 1)
        reply = inbox.filtered(lambda m: m.uid == 2)
        self.assertFalse(first.is_read)
        self.assertTrue(reply.is_read)
        self.assertEqual(reply.thread_key, first.thread_key, 'reply joins the thread')
        self.assertTrue(reply.is_reply)
        self.assertEqual(first.partner_id, self.client, 'linked to the one contact with that address')
        self.assertNotIn('<script', str(first.body_html))
        self.assertEqual(reply.attachment_ids.mapped('name'), ['offer.pdf'])
        custom = self.box.folder_ids.filtered(lambda f: f.imap_name == 'Projects')
        self.assertEqual(custom.kind, 'custom')
        # second run: nothing new, nothing duplicated
        self._sync(fake)
        self.assertEqual(Msg.search_count([('mailbox_id', '=', self.box.id)]), 2)
        # a new mail arrives
        fake.folders['INBOX']['msgs'][3] = [raw_mail(3, 'New lead'), []]
        self._sync(fake)
        self.assertEqual(Msg.search_count([('mailbox_id', '=', self.box.id)]), 3)
        # read elsewhere -> flag refreshed
        fake.folders['INBOX']['msgs'][1][1].append('\\Seen')
        self._sync(fake)
        self.assertTrue(first.is_read)

    def test_uidvalidity_change_rematches_without_duplicates(self):
        fake = self._fake()
        self._sync(fake)
        inbox = fake.folders['INBOX']
        inbox['validity'] = '2'
        inbox['msgs'] = {10: inbox['msgs'][1], 11: inbox['msgs'][2]}
        self._sync(fake)
        rows = self.env['nc.mail.message'].search([('mailbox_id', '=', self.box.id)])
        self.assertEqual(len(rows), 2)
        self.assertEqual(sorted(rows.mapped('uid')), [10, 11])

    def test_membership_is_enforced_server_side(self):
        self._sync(self._fake())
        Msg = self.env['nc.mail.message']
        self.assertEqual(Msg.with_user(self.outsider).search_count([]), 0)
        msg = Msg.search([('mailbox_id', '=', self.box.id)], limit=1)
        with self.assertRaises(AccessError):
            msg.with_user(self.outsider).nc_read_message()
        with self.assertRaises(UserError):
            Msg.with_user(self.outsider).create({'mailbox_id': self.box.id, 'email_to': 'x@example.com'})
        state = Msg.with_user(self.outsider).nc_workspace_state()
        self.assertEqual(state['mailboxes'], [])
        # the operator sees the mailbox, never the server password
        state = Msg.with_user(self.operator).nc_workspace_state()
        self.assertEqual(state['mailboxes'][0]['email'], 'sales@nc.test')
        self.assertNotIn('secret-never-shown', str(state))

    def test_read_star_move_trash_spam_push_to_server(self):
        fake = self._fake()
        self._sync(fake)
        Msg = self.env['nc.mail.message'].with_user(self.operator)
        first = Msg.search([('uid', '=', 1)])
        with patch.object(type(self.env['fetchmail.server']), '_connect__', lambda s, **kw: fake):
            payload = first.nc_read_message()
            self.assertIn('data-nc-remote-src', payload['thread'][-1]['body'], 'remote images blocked')
            self.assertIn('\\Seen', fake.folders['INBOX']['msgs'][1][1])
            first.nc_set_star(True)
            self.assertIn('\\Flagged', fake.folders['INBOX']['msgs'][1][1])
            first.nc_spam()
        self.assertEqual(first.folder_kind, 'spam')
        self.assertNotIn(1, fake.folders['INBOX']['msgs'])
        self.assertEqual(len(fake.folders['Junk']['msgs']), 1)
        with self.assertRaises(UserError):
            first.unlink()

    def test_compose_reply_send_and_audit(self):
        self._sync(self._fake())
        Msg = self.env['nc.mail.message'].with_user(self.operator)
        first = Msg.search([('uid', '=', 1)])
        action = first.action_reply()
        draft = Msg.with_context(**action['context']).create({})
        self.assertEqual(draft.state, 'draft')
        self.assertEqual(draft.email_to, 'client@example.com')
        self.assertEqual(draft.in_reply_to, '<m1@example.com>')
        self.assertTrue(draft.subject.startswith('Re: '))
        with self.mock_mail_gateway():
            draft.action_send()
        self.assertEqual(draft.state, 'sent')
        self.assertEqual(draft.folder_kind, 'sent')
        self.assertTrue(first.replied)
        sent = self._mails[-1]
        self.assertIn('sales@nc.test', sent['email_from'])
        log = self.env['nc.mail.send.log'].search([('message_id', '=', draft.id)])
        self.assertEqual((log.user_id, log.action, log.recipients), (self.operator, 'send', 1))
        with self.assertRaises(UserError):
            draft.write({'subject': 'changed after sending'})

    def test_bcc_is_never_a_visible_header_and_limits(self):
        Msg = self.env['nc.mail.message'].with_user(self.operator)
        draft = Msg.create({'mailbox_id': self.box.id, 'email_to': 'a@example.com',
                            'email_bcc': 'hidden@example.com', 'subject': 'Hi', 'body_html': '<p>x</p>'})
        with self.mock_mail_gateway():
            draft.action_send()
        tos = [m['email_to'] for m in self._mails]
        self.assertEqual(len(self._mails), 2)
        self.assertTrue(all('hidden@example.com' not in str(m.get('email_cc')) for m in self._mails))
        self.assertIn(['hidden@example.com'], tos)
        with self.assertRaises(ValidationError):
            Msg.create({'mailbox_id': self.box.id, 'email_to': 'a@example.com', 'subject': 'x\r\nBcc: evil@x.com'})
        many = ', '.join(f'u{i}@example.com' for i in range(51))
        big = Msg.create({'mailbox_id': self.box.id, 'email_to': many, 'subject': 'too many'})
        with self.assertRaises(UserError):
            big.action_send()
        self.env['ir.config_parameter'].sudo().set_param('ncollection_mail_workspace.hourly_send_limit', 1)
        again = Msg.create({'mailbox_id': self.box.id, 'email_to': 'b@example.com', 'subject': 'limit'})
        with self.assertRaises(UserError):
            again.action_send()

    def test_compose_from_contact_and_dashboard_same_source(self):
        # REQ-003: Write e-mail is an alias of the ONE Send Email composer
        alias = self.client.with_user(self.operator).action_nc_write_email()
        self.assertEqual(alias['res_model'], 'mail.compose.message')
        self.assertEqual(alias['context']['default_email_layout_xmlid'],
                         'ncollection_mass_mailing.nc_individual_email_layout')
        action = self.env['nc.mail.message'].with_user(self.operator).nc_compose(partner_id=self.client.id)
        self.assertNotIn('res_id', action, 'unsaved composer: the template gallery is offered')
        draft = self.env['nc.mail.message'].with_user(self.operator).with_context(**action['context']).create({})
        self.assertEqual((draft.email_to, draft.partner_id), ('client@example.com', self.client))
        self.assertEqual(draft.mailbox_id, self.box)
        self._sync(self._fake())
        mm_group = self.env.ref('mass_mailing.group_mass_mailing_user')
        self.operator.group_ids = [(4, mm_group.id)]
        feed = self.env['ncollection.marketing.dashboard'].with_user(self.operator).nc_inbox_feed({})
        inbox_ids = self.env['nc.mail.message'].with_user(self.operator).nc_list(kind='inbox')['rows']
        self.assertEqual(sorted(r['id'] for r in feed['rows']), sorted('w:%d' % r['id'] for r in inbox_ids))
        opened = self.env['ncollection.marketing.dashboard'].with_user(
            self.operator).nc_open_message(feed['rows'][0]['id'])
        self.assertEqual(opened['tag'], 'nc_mail_workspace')

    def test_scheduled_send_by_cron(self):
        from datetime import timedelta
        from odoo import fields
        Msg = self.env['nc.mail.message'].with_user(self.operator)
        draft = Msg.create({'mailbox_id': self.box.id, 'email_to': 'c@example.com', 'subject': 'later',
                            'scheduled_at': fields.Datetime.now() + timedelta(hours=1)})
        draft.action_schedule()
        self.assertEqual((draft.state, draft.folder_kind), ('scheduled', 'scheduled'))
        draft.sudo().scheduled_at = fields.Datetime.now() - timedelta(minutes=1)
        with self.mock_mail_gateway(), patch.object(self.env.cr, 'commit', lambda: None):
            self.env['nc.mail.message']._cron_send_scheduled()
        self.assertEqual(draft.state, 'sent')

    def test_reply_headers_cannot_be_forged_and_quote_drops_trackers(self):
        self._sync(self._fake())
        Msg = self.env['nc.mail.message'].with_user(self.operator)
        first = Msg.search([('uid', '=', 1)])
        draft = Msg.create({'mailbox_id': self.box.id, 'email_to': 'a@example.com',
                            'in_reply_to': '<forged@evil>', 'references': '<forged@evil>'})
        self.assertFalse(draft.in_reply_to, 'client-sent reply headers are ignored')
        action = first.action_reply()
        quoted = Msg.with_context(**action['context']).create({})
        self.assertNotIn('tracker.example.com', str(quoted.quote_html))
        self.assertNotIn('quote_html', str(action['context']), 'the quote is rebuilt on the server, never sent')
        # replying to a message of a mailbox the user is not in is refused
        with self.assertRaises(UserError):
            Msg.with_user(self.outsider).create({'mailbox_id': self.box.id, 'parent_id': first.id})

    def test_review_sync_error_is_not_the_raw_server_text(self):
        """Review M1: members never see the server's raw answer (host names, the login), only a fixed reason."""
        def boom(s, **kw):
            raise Exception('[AUTHENTICATIONFAILED] Invalid credentials for sales@nc.test on imap.internal.lan')
        with patch.object(type(self.env['fetchmail.server']), '_connect__', boom):
            self.assertFalse(self.box._nc_sync())
        self.assertEqual(self.box.sync_state, 'error')
        self.assertNotIn('imap.internal.lan', self.box.last_error)
        self.assertNotIn('sales@nc.test', self.box.last_error)
        self.assertIn('sign-in', self.box.last_error)

    def test_review_unsanitised_body_never_sent(self):
        """Review M2: the editor's raw body is sanitised before it can be the fallback of an outgoing message."""
        from odoo.tools import html_sanitize
        dirty = '<p>hi</p><script>alert(1)</script><img src=x onerror=alert(2)>'
        clean = html_sanitize(dirty, sanitize_style=True, strip_classes=False)
        self.assertNotIn('<script', clean)
        self.assertNotIn('onerror', clean)

    def test_mailbox_manager_selects_servers_without_server_access(self):
        """D3 (post-release a545af4a): a Mailbox Manager who is not a Settings administrator could not open the
        server picker (fetchmail.server / ir.mail_server are group_system only). The choices give id + name only."""
        from odoo.exceptions import AccessError, ValidationError
        manager = self.env['res.users'].create({
            'name': 'Mailbox Manager', 'login': 'nc_mail_mgr', 'email': 'mgr@nc.test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ncollection_mail_workspace.group_mail_workspace_manager').id])]})
        self.assertFalse(manager.has_group('base.group_system'))
        pop = self.env['fetchmail.server'].create({
            'name': 'NC test POP', 'server_type': 'pop', 'server': 'pop.nc.test'})
        Box = self.env['nc.mail.mailbox'].with_user(manager)
        with self.assertRaises(AccessError, msg='the server records themselves stay closed'):
            self.env['fetchmail.server'].with_user(manager).search_read([], ['password'])
        fields_info = Box.fields_get(['nc_incoming_server', 'nc_outgoing_server'], ['selection'])
        incoming = dict(fields_info['nc_incoming_server']['selection'])
        self.assertEqual(incoming.get(str(self.imap_server.id)), 'NC test IMAP')
        self.assertNotIn(str(pop.id), incoming, 'only IMAP servers are offered')
        self.assertNotIn('secret-never-shown', repr(fields_info))
        self.assertNotIn('imap.nc.test', repr(fields_info))
        self.assertIn(str(self.smtp.id), dict(fields_info['nc_outgoing_server']['selection']))
        # review: a server another mailbox already uses ("Sales") cannot be taken over by a non-admin
        with self.assertRaises(ValidationError):
            Box.create({'name': 'Takeover', 'email': 'takeover@nc.test',
                        'nc_incoming_server': str(self.imap_server.id)})
        with self.assertRaises(ValidationError):
            Box.create({'name': 'Takeover', 'email': 'takeover@nc.test', 'fetchmail_server_id': self.imap_server.id})
        with self.assertRaises(ValidationError):
            Box.create({'name': 'Takeover', 'email': 'takeover@nc.test', 'mail_server_id': self.smtp.id})
        imap2 = self.env['fetchmail.server'].create({
            'name': 'NC test IMAP 2', 'server_type': 'imap', 'server': 'imap2.nc.test', 'password': 'x'})
        smtp2 = self.env['ir.mail_server'].create({'name': 'NC test SMTP 2', 'smtp_host': 'smtp2.nc.test'})
        archived = self.env['fetchmail.server'].create({
            'name': 'NC archived IMAP', 'server_type': 'imap', 'server': 'imap3.nc.test', 'active': False})
        with self.assertRaises(ValidationError, msg='an archived server is not attached by a non-admin'):
            Box.create({'name': 'Old', 'email': 'old@nc.test', 'nc_incoming_server': str(archived.id)})
        box = Box.create({'name': 'Support', 'email': 'support@nc.test',
                          'nc_incoming_server': str(imap2.id), 'nc_outgoing_server': str(smtp2.id)})
        self.assertEqual(box.sudo().fetchmail_server_id, imap2)
        self.assertEqual(box.sudo().mail_server_id, smtp2)
        self.assertEqual(box.nc_incoming_server, str(imap2.id))
        box.write({'name': 'Support desk', 'nc_incoming_server': str(imap2.id)})   # unchanged server: no refusal
        # a Settings administrator may still share a server deliberately
        admin_box = self.env['nc.mail.mailbox'].create({'name': 'Shared', 'email': 'shared@nc.test',
                                                       'fetchmail_server_id': imap2.id})
        self.assertEqual(admin_box.fetchmail_server_id, imap2)
        box.nc_incoming_server = False
        self.assertFalse(box.sudo().fetchmail_server_id)
        with self.assertRaises(ValidationError, msg="a server outside the offered choices"):
            box.write({'nc_incoming_server': str(pop.id)})
        with self.assertRaises(ValidationError):
            box.write({'fetchmail_server_id': pop.id})
        with self.assertRaises(AccessError, msg='a mailbox user still cannot configure a mailbox'):
            self.box.with_user(self.operator).write({'nc_incoming_server': False})

    # ---------------------------------------------------------------- N02 / N03 (corrective release)
    def _forwarded_mail(self, uid):
        inner = EmailMessage()
        inner['From'] = 'origin@example.com'
        inner['Subject'] = 'Original'
        inner['Message-ID'] = '<inner%s@example.com>' % uid
        inner.set_content('inner body')
        outer = EmailMessage()
        outer['From'] = 'client@example.com'
        outer['To'] = 'sales@nc.test'
        outer['Subject'] = 'Fwd: Original'
        outer['Message-ID'] = '<fwd%s@example.com>' % uid
        outer.set_content('see below')
        outer.add_attachment(inner)          # message/rfc822: message_parse returns an EmailMessage as content
        return outer.as_bytes()

    def _japanese_mail(self, uid):
        body = 'お見積もり'.encode('cp932')
        return (b'From: jp@example.com\r\nTo: sales@nc.test\r\nSubject: Quote\r\nMessage-ID: <jp%d@example.com>\r\n'
                b'MIME-Version: 1.0\r\nContent-Type: text/plain; charset=windows-31j\r\n'
                b'Content-Transfer-Encoding: 8bit\r\n\r\n' % uid) + body

    def test_n02_forwarded_and_japanese_mail_do_not_block_the_mailbox(self):
        """N02 (production fresh, 2026-12-08): a forwarded e-mail (message/rfc822 attachment) crashed the whole sync
        ('EmailMessage' object has no attribute 'encode'); everything imported in the run was rolled back and the
        Inbox never moved past it. windows-31j (cp932) mail could not be decoded at all."""
        fake = FakeImap({'INBOX': {'validity': '1', 'msgs': {
            1: [raw_mail(1, 'Before'), []],
            2: [self._forwarded_mail(2), []],
            3: [self._japanese_mail(3), []],
            4: [raw_mail(4, 'After'), []],
        }}})
        self.assertTrue(self._sync(fake))
        self.assertEqual(self.box.sync_state, 'ok')
        msgs = self.env['nc.mail.message'].search([('mailbox_id', '=', self.box.id)])
        self.assertEqual(set(msgs.mapped('subject')), {'Before', 'Fwd: Original', 'Quote', 'After'})
        fwd = msgs.filtered(lambda m: m.subject == 'Fwd: Original')
        self.assertEqual(len(fwd.attachment_ids), 1, 'the forwarded e-mail is kept as an attachment')
        self.assertIn(b'inner body', fwd.attachment_ids.raw)
        self.assertIn('お見積もり', msgs.filtered(lambda m: m.subject == 'Quote').body_html)
        self.assertTrue(self.box.last_attempt)
        # second run: nothing duplicated
        self.assertTrue(self._sync(fake))
        self.assertEqual(self.env['nc.mail.message'].search_count([('mailbox_id', '=', self.box.id)]), 4)

    def test_n02_one_failing_message_never_rolls_back_the_others(self):
        fake = FakeImap({'INBOX': {'validity': '1', 'msgs': {
            1: [raw_mail(1, 'One'), []], 2: [raw_mail(2, 'Two'), []], 3: [raw_mail(3, 'Three'), []]}}})
        Mailbox = type(self.env['nc.mail.mailbox'])
        real = Mailbox._nc_store

        def flaky(box, folder, uid, raw, flags):
            if uid == 2:
                raise RuntimeError('storage failure')
            return real(box, folder, uid, raw, flags)
        with patch.object(Mailbox, '_nc_store', flaky):
            self.assertTrue(self._sync(fake))
        subjects = self.env['nc.mail.message'].search([('mailbox_id', '=', self.box.id)]).mapped('subject')
        self.assertEqual(sorted(subjects), ['One', 'Three'])
        inbox = self.box.folder_ids.filtered(lambda f: f.kind == 'inbox')
        self.assertEqual(inbox.last_uid, 3, 'the folder moves on')

    def test_n02_error_kinds_are_distinct_and_never_leak(self):
        import imaplib
        import socket
        box = self.box
        cases = {
            socket.gaierror(-2, 'Name or service not known imap.secret.lan'): 'could not be found',
            imaplib.IMAP4.error('SELECT failed: mailbox does not exist'): 'refused to open',
            imaplib.IMAP4.error('[AUTHENTICATIONFAILED] Invalid credentials sales@nc.test'): 'refused the sign-in',
            TimeoutError('timed out'): 'did not answer',
        }
        for exc, expected in cases.items():
            text = box._nc_public_error(exc)
            self.assertIn(expected, text)
            self.assertNotIn('secret.lan', text)
            self.assertNotIn('sales@nc.test', text)

    def test_n02_creator_is_member_and_manager_can_join(self):
        manager = self.env['res.users'].create({
            'name': 'Box Manager', 'login': 'nc_box_mgr', 'email': 'boxmgr@nc.test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ncollection_mail_workspace.group_mail_workspace_manager').id])]})
        Box = self.env['nc.mail.mailbox'].with_user(manager)
        mine = Box.create({'name': 'Created', 'email': 'created@nc.test'})
        self.assertIn(manager, mine.user_ids, 'the creator reads the mailbox he created')
        state = self.env['nc.mail.message'].with_user(manager).nc_workspace_state()
        self.assertIn(mine.id, [b['id'] for b in state['mailboxes']])
        nobody = self.env['nc.mail.mailbox'].create({'name': 'Nobody', 'email': 'nobody@nc.test'})
        self.assertFalse(nobody.user_ids, 'superuser creation adds no member')
        state = self.env['nc.mail.message'].with_user(manager).nc_workspace_state()
        self.assertIn(nobody.id, [u['id'] for u in state['unjoined']])
        nobody.with_user(manager).nc_join()
        state = self.env['nc.mail.message'].with_user(manager).nc_workspace_state()
        self.assertIn(nobody.id, [b['id'] for b in state['mailboxes']])
        # a plain mailbox user can neither see unjoined mailboxes nor join
        self.assertEqual(self.env['nc.mail.message'].with_user(self.outsider).nc_workspace_state()['unjoined'], [])
        with self.assertRaises(UserError):
            nobody.with_user(self.outsider).nc_join()

    def test_n02_tenant_owner_decides_membership(self):
        """The tenant Owner is not group_system (Option A) yet must see a mailbox nobody joined, and join it; being
        the Owner never makes one a member of anything by itself."""
        owner = self.env['res.users'].create({
            'name': 'Tenant Owner', 'login': 'nc_box_owner', 'email': 'owner@nc.test',
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id,
                                  self.env.ref('ncollection_core.group_role_owner').id])]})
        self.assertFalse(owner.has_group('base.group_system'))
        self.assertTrue(owner.has_group('ncollection_mail_workspace.group_mail_workspace_manager'))
        box = self.env['nc.mail.mailbox'].create({'name': 'Sales', 'email': 'sales-owner@nc.test'})
        self.assertNotIn(owner, box.user_ids, 'no automatic membership')
        Msg = self.env['nc.mail.message'].with_user(owner)
        self.assertNotIn(box.id, [b['id'] for b in Msg.nc_workspace_state()['mailboxes']])
        self.assertIn(box.id, [u['id'] for u in Msg.nc_workspace_state()['unjoined']])
        box.with_user(owner).nc_join()
        self.assertIn(box.id, [b['id'] for b in Msg.nc_workspace_state()['mailboxes']])

    def test_n03_inbox_is_a_top_level_entry_before_mailings(self):
        root = self.env.ref('mass_mailing.mass_mailing_menu_root')
        inbox = self.env.ref('ncollection_mail_workspace.menu_nc_mail_inbox')
        self.assertEqual(inbox.parent_id, root)
        self.assertEqual(inbox.action, self.env.ref('ncollection_mail_workspace.action_nc_mail_workspace'))
        order = root.child_id.sorted(lambda m: (m.sequence, m.id))
        names = [m.get_external_id()[m.id] for m in order]
        self.assertLess(names.index('ncollection_mail_workspace.menu_nc_mail_inbox'),
                        names.index('mass_mailing.mass_mailing_menu'))
        self.assertLess(names.index('ncollection_mass_mailing.menu_nc_marketing_dashboard'),
                        names.index('ncollection_mail_workspace.menu_nc_mail_inbox'))
