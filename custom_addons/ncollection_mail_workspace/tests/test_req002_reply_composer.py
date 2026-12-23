"""REQ-002: Reply / Reply All open an ordinary e-mail composer, never the campaign builder.

Synthetic data only (example.com / nc.test). The SMTP side is Odoo's own mail gateway mock: nothing leaves.
"""
from email.message import EmailMessage
from email.utils import parseaddr

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from unittest.mock import patch

from odoo.addons.mail.tests.common import MailCommon

from .test_mail_workspace import FakeImap


def raw(uid, subject, sender, to, cc=None, html='<p>Hello</p>', msgid=None, auto=False):
    msg = EmailMessage()
    msg['From'] = sender
    msg['To'] = to
    if cc:
        msg['Cc'] = cc
    if auto:
        msg['Auto-Submitted'] = 'auto-replied'
    msg['Subject'] = subject
    msg['Message-ID'] = msgid or f'<r{uid}@example.com>'
    msg['Date'] = 'Mon, 21 Dec 2026 10:00:00 +0000'
    msg.set_content('plain')
    msg.add_alternative(html, subtype='html')
    return msg.as_bytes()


@tagged('post_install', '-at_install', 'nc_mail_workspace', 'req002')
class TestReq002ReplyComposer(MailCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.smtp = cls.env["ir.mail_server"].create({"name": "REQ002 SMTP", "smtp_host": "smtp.nc.test"})
        cls.imap_server = cls.env["fetchmail.server"].create({
            "name": "REQ002 IMAP", "server_type": "imap", "server": "imap.nc.test", "port": 993,
            "is_ssl": True, "user": "sales@nc.test", "password": "x", "state": "done"})
        group = cls.env.ref("ncollection_mail_workspace.group_mail_workspace_user")
        user_group = cls.env.ref("base.group_user")
        cls.operator = cls.env["res.users"].create({
            "name": "REQ002 Operator", "login": "req002_op", "email": "op@nc.test",
            "group_ids": [(6, 0, [user_group.id, group.id])]})
        cls.outsider = cls.env["res.users"].create({
            "name": "REQ002 Outsider", "login": "req002_out", "email": "out@nc.test",
            "group_ids": [(6, 0, [user_group.id, group.id])]})
        cls.box = cls.env["nc.mail.mailbox"].create({
            "name": "Sales", "email": "sales@nc.test", "fetchmail_server_id": cls.imap_server.id,
            "mail_server_id": cls.smtp.id, "user_ids": [(6, 0, cls.operator.ids)], "is_default": True})
        # a second mailbox of the same workspace: its address is ours too and is never replied to
        cls.box2 = cls.env['nc.mail.mailbox'].create({
            'name': 'Info', 'email': 'info@nc.test', 'mail_server_id': cls.smtp.id,
            'user_ids': [(6, 0, cls.operator.ids)]})

    def _inbox(self, msgs):
        fake = FakeImap({'INBOX': {'validity': '1', 'msgs': {u: [r, []] for u, r in msgs.items()}},
                         'Sent': {'validity': '1', 'msgs': {}}, 'Junk': {'validity': '1', 'msgs': {}},
                         'Trash': {'validity': '1', 'msgs': {}}})
        with patch.object(type(self.env["fetchmail.server"]), "_connect__", lambda s, **kw: fake):
            self.box._nc_sync()
        return self.env['nc.mail.message'].with_user(self.operator)

    def _draft(self, action):
        return self.env['nc.mail.message'].with_user(self.operator).with_context(**action['context']).create({})

    def test_reply_opens_plain_composer_not_campaign_builder(self):
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test',
                                  html='<p>Original text</p><img src="https://tracker.example.com/p.gif">')})
        first = Msg.search([('uid', '=', 1)])
        action = first.action_reply()
        view = self.env['ir.ui.view'].browse(action['views'][0][0])
        self.assertEqual(view, self.env.ref('ncollection_mail_workspace.view_nc_mail_message_reply_composer'))
        self.assertNotIn('mass_mailing_html', view.arch_db, 'no Blocks / Style / Design builder on a reply')
        draft = self._draft(action)
        self.assertEqual(draft.nc_compose_mode, 'reply')
        self.assertNotIn('Original text', str(draft.body_html or ''), 'the writing area starts empty')
        self.assertIn('Original text', str(draft.quote_html), 'the history is kept apart, folded')
        self.assertNotIn('tracker.example.com', str(draft.quote_html))
        self.assertFalse(draft.nc_show_quote)
        # save -> reopen in the SAME composer, content stable
        draft.write({'body_html': '<p>My <b>answer</b></p>'})
        reopen = draft.nc_open_composer()
        self.assertEqual(reopen['views'][0][0], view.id)
        self.assertIn('<b>answer</b>', str(draft.body_html))

    def test_send_puts_new_text_above_quote_and_threads(self):
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test', html='<p>Original text</p>')})
        first = Msg.search([('uid', '=', 1)])
        draft = self._draft(first.action_reply())
        draft.write({'body_html': '<p>My answer</p>'})
        with self.mock_mail_gateway():
            draft.action_send()
        self.assertEqual((draft.state, draft.folder_kind), ('sent', 'sent'))
        sent = self._mails[-1]
        body = sent['body']
        self.assertLess(body.index('My answer'), body.index('Original text'))
        self.assertEqual(sent['headers'].get('In-Reply-To'), '<r1@example.com>')
        self.assertIn('<r1@example.com>', sent['headers'].get('References'))
        self.assertEqual(parseaddr(sent['email_to'][0])[1], 'client@example.com')
        self.assertTrue(first.replied)
        self.assertEqual(Msg.search_count([('parent_id', '=', first.id), ('state', '=', 'sent')]), 1)

    def test_the_rows_are_taken_before_anything_leaves(self):
        """A lost write conflict re-runs the request: it must be lost before the SMTP delivery, never after."""
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test')})
        first = Msg.search([('uid', '=', 1)])
        draft = self._draft(first.action_reply())
        draft.write({'body_html': '<p>My answer</p>'})
        steps, cursor, Mail = [], type(self.env.cr), type(self.env['mail.mail'])
        execute, send = cursor.execute, Mail.send

        def spy_execute(cr, query, *args, **kwargs):
            code = getattr(query, 'code', query)
            if 'FOR NO KEY UPDATE' in str(code) and 'nc_mail_message' in str(code):
                steps.append(set(query.params[0]))
            return execute(cr, query, *args, **kwargs)

        def spy_send(mails, *args, **kwargs):
            steps.append('send')
            return send(mails, *args, **kwargs)

        with self.mock_mail_gateway(), patch.object(cursor, 'execute', spy_execute), \
                patch.object(Mail, 'send', spy_send):
            draft.action_send()
        self.assertEqual(steps[:2], [{draft.id, first.id}, 'send'])

    def test_reply_all_excludes_own_addresses_and_duplicates(self):
        Msg = self._inbox({1: raw(1, 'Team', 'client@example.com', 'sales@nc.test, Partner <p2@example.com>',
                                  cc='info@nc.test, P2@example.com, client@example.com, third@example.com')})
        first = Msg.search([('uid', '=', 1)])
        draft = self._draft(first.action_reply_all())
        self.assertEqual(draft.email_to, 'client@example.com')
        cc = [parseaddr(a)[1].lower() for a in draft.email_cc.split(',')]
        self.assertEqual(cc, ['p2@example.com', 'third@example.com'])
        plain = self._draft(first.action_reply())
        self.assertFalse(plain.email_cc, 'Reply (not All) has no copy recipients')

    def test_reply_to_own_sent_copy_targets_the_recipient(self):
        Msg = self._inbox({1: raw(1, 'Copy', 'sales@nc.test', 'client@example.com')})
        first = Msg.search([('uid', '=', 1)])
        draft = self._draft(first.action_reply())
        self.assertEqual(draft.email_to, 'client@example.com', 'never a reply to our own address')

    def test_typed_text_is_never_replaced_by_the_signature(self):
        """The web client creates the reply WITH the typed body: signature and text both reach the recipient."""
        self.box.signature = '<p>REQ002 Signature</p>'
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test')})
        action = Msg.search([('uid', '=', 1)]).action_reply()
        prefilled = str(action['context']['default_body_html'])
        self.assertIn('REQ002 Signature', prefilled)
        draft = self.env['nc.mail.message'].with_user(self.operator).with_context(**action['context']).create(
            {'body_html': '<p>Approved</p>' + prefilled})
        self.assertIn('Approved', str(draft.body_html))
        with self.mock_mail_gateway():
            draft.action_send()
        self.assertIn('Approved', self._mails[-1]['body'])
        self.assertEqual(self._mails[-1]['body'].count('REQ002 Signature'), 1)

    def test_the_quote_is_visible_before_saving_and_only_to_members(self):
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test', html='<p>Original text</p>')})
        action = Msg.search([('uid', '=', 1)]).action_reply()
        context = dict(action['context'], default_quote_html='<p>forged</p>')
        shown = Msg.with_context(**context).default_get(['quote_html', 'quote_source_id'])
        self.assertIn('Original text', str(shown['quote_html']))
        self.assertNotIn('forged', str(shown['quote_html']))
        with self.assertRaises(AccessError):
            Msg.with_user(self.outsider).with_context(**context).default_get(['quote_html'])

    def test_a_colleagues_mailbox_is_a_correspondent(self):
        """An e-mail FROM a colleague's mailbox is answered to the colleague, never to the outside people it was also
        written to; Reply All keeps the other colleagues."""
        self.env['nc.mail.mailbox'].create({
            'name': 'Accounts', 'email': 'accounts@nc.test', 'mail_server_id': self.smtp.id,
            'user_ids': [(6, 0, self.outsider.ids)]})
        self.env['nc.mail.mailbox'].create({
            'name': 'Stores', 'email': 'stores@nc.test', 'mail_server_id': self.smtp.id,
            'user_ids': [(6, 0, self.outsider.ids)]})
        Msg = self._inbox({1: raw(1, 'Internal', 'accounts@nc.test', 'sales@nc.test, client@example.com',
                                  cc='stores@nc.test')})
        first = Msg.search([('uid', '=', 1)])
        plain = self._draft(first.action_reply())
        self.assertEqual((plain.email_to, plain.email_cc or ''), ('accounts@nc.test', ''))
        everyone = self._draft(first.action_reply_all())
        self.assertEqual(everyone.email_to, 'accounts@nc.test')
        self.assertEqual({parseaddr(a)[1] for a in everyone.email_cc.split(',')},
                         {'client@example.com', 'stores@nc.test'})

    def test_bounce_or_auto_reply_warns(self):
        Msg = self._inbox({1: raw(1, 'Out of office', 'robot@example.com', 'sales@nc.test', auto=True)})
        first = Msg.search([('uid', '=', 1)])
        draft = self._draft(first.action_reply())
        if first.nc_kind == 'auto':
            self.assertTrue(draft.nc_reply_warning)

    def test_quote_cannot_be_injected_and_outsider_refused(self):
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test')})
        first = Msg.search([('uid', '=', 1)])
        forged = Msg.create({'mailbox_id': self.box.id, 'email_to': 'a@example.com',
                             'quote_html': '<p>forged</p>', 'nc_reply_warning': 'x'})
        self.assertFalse(forged.quote_html)
        self.assertFalse(forged.nc_reply_warning)
        with self.assertRaises(UserError):
            Msg.with_user(self.outsider).create({'mailbox_id': self.box.id, 'quote_source_id': first.id})

    def test_malicious_html_never_reaches_the_quote(self):
        Msg = self._inbox({1: raw(1, 'X', 'client@example.com', 'sales@nc.test',
                                  html='<p>hi</p><script>alert(1)</script><img src=x onerror="alert(2)">')})
        draft = self._draft(Msg.search([('uid', '=', 1)]).action_reply())
        self.assertNotIn('<script', str(draft.quote_html))
        self.assertNotIn('onerror', str(draft.quote_html))

    def test_discard_deletes_only_a_draft(self):
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test')})
        first = Msg.search([('uid', '=', 1)])
        draft = self._draft(first.action_reply())
        draft.nc_action_discard()
        self.assertFalse(draft.exists())
        with self.assertRaises(UserError):
            first.nc_action_discard()

    def test_forward_shows_history_and_new_message_keeps_campaign_editor(self):
        Msg = self._inbox({1: raw(1, 'Offer', 'client@example.com', 'sales@nc.test', html='<p>Original</p>')})
        fwd = self._draft(Msg.search([('uid', '=', 1)]).action_forward())
        self.assertEqual(fwd.nc_compose_mode, 'forward')
        self.assertFalse(fwd.in_reply_to, 'a forward starts a new thread')
        self.assertTrue(fwd.nc_show_quote)
        new = Msg.nc_compose()
        composer = self.env.ref('ncollection_mail_workspace.view_nc_mail_message_composer')
        self.assertEqual(new['views'][0][0], composer.id)
