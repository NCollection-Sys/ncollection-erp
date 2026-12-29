# -*- coding: utf-8 -*-
"""Email Status of the LAST e-mail sent to a mailing contact: campaign and individual e-mails, opened, replied and
bounced, nothing for a contact never written to, "e-mail sent" where nobody can know."""
import re
from email.message import EmailMessage

from lxml import etree

from odoo import Command
from odoo.tests import HttpCase, tagged

from odoo.addons.mail.tests.common import MailCommon

PICTURE = re.compile(r'src="([^"]+/mail/track/[^"]+blank\.gif)"')


@tagged('post_install', '-at_install')
class TestEmailStatus(MailCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.list = cls.env['mailing.list'].create({'name': 'Status'})
        cls.contact, cls.quiet = cls.env['mailing.contact'].create([
            {'name': 'Reader', 'email': 'Reader.Status@Example.com', 'list_ids': [Command.link(cls.list.id)]},
            {'name': 'Quiet', 'email': 'quiet.status@example.com'}])

    def _state(self, contact=None):
        contact = contact or self.contact
        contact.invalidate_recordset()
        return contact.nc_email_state

    def _campaign(self):
        mailing = self.env['mailing.mailing'].create({
            'name': 'M', 'subject': 'Offer', 'body_html': '<p>Offer</p>', 'mailing_type': 'mail',
            'mailing_model_id': self.env['ir.model']._get('mailing.list').id,
            'contact_list_ids': [Command.set(self.list.ids)]})
        with self.mock_mail_gateway(mail_unlink_sent=False):
            mailing.action_send_mail()
            sent = list(self._mails)
        return mailing, sent

    def _individual(self, partners=None, contact=None):
        contact = contact or self.contact
        partners = partners or contact._nc_recipient_partner(contact.email_normalized)
        with self.mock_mail_gateway(mail_unlink_sent=False):
            message = contact.message_post(body='Hello', subject='Hello', message_type='comment',
                                           subtype_xmlid='mail.mt_comment', partner_ids=partners.ids)
            sent = list(self._mails)
        return message, sent

    def _open(self, body):
        """Load the e-mail's picture as the recipient's mail program does."""
        self.env.flush_all()
        url = PICTURE.search(str(body)).group(1)
        self.assertEqual(self.url_open('/mail/track/' + url.split('/mail/track/')[1]).status_code, 200)
        self.env.invalidate_all()

    # ------------------------------------------------------------------ campaign
    def test_campaign_unread_read_and_replied(self):
        self.assertEqual(self._state(), False, 'never written to: empty')
        mailing, sent = self._campaign()
        self.assertEqual(self._state(), 'unread')
        self._open(sent[0]['body'])
        self.assertEqual(self._state(), 'read')
        mailing.mailing_trace_ids.set_replied()
        self.assertEqual(self._state(), 'replied')
        self.assertEqual(self._state(self.quiet), False)

    def test_bounce_is_not_unread_and_a_skipped_recipient_was_not_written_to(self):
        mailing, _sent = self._campaign()
        mailing.mailing_trace_ids.set_bounced()
        self.assertEqual(self._state(), 'failed')
        mailing.mailing_trace_ids.set_canceled()
        self.assertEqual(self._state(), False)

    # ------------------------------------------------------------------ individual
    def test_individual_email_is_tracked_and_the_newest_one_wins(self):
        mailing, _sent = self._campaign()
        mailing.mailing_trace_ids.write({'sent_datetime': '2026-01-01 10:00:00', 'trace_status': 'reply'})
        self.assertEqual(self._state(), 'replied')
        _message, sent = self._individual()
        self.assertEqual(self._state(), 'unread', 'a newer e-mail starts again')
        self.assertNotIn('/mail/track/', str(sent[0].get('body_alternative') or ''))
        self._open(sent[0]['body'])
        self.assertEqual(self._state(), 'read')

    def test_own_sent_copy_is_not_an_opening(self):
        _message, sent = self._individual()
        path = '/mail/track/' + PICTURE.search(str(sent[0]['body'])).group(1).split('/mail/track/')[1]
        self.authenticate('admin', 'admin')
        self.assertEqual(self.url_open(path).status_code, 200)
        self.assertEqual(self._state(), 'unread')

    def test_a_forged_token_is_refused(self):
        track = self.env['nc.email.track'].create({'email': 'reader.status@example.com', 'tracked': True,
                                                   'sent_datetime': '2026-01-01 10:00:00'})
        self.assertNotEqual(self.url_open('/mail/track/nc/%d/%s/blank.gif' % (track.id, 'x' * 64)).status_code, 200)
        self.assertEqual(self._state(), 'unread')

    def test_reply_through_the_gateway_automatic_answer_excluded(self):
        message, _sent = self._individual()
        for auto, expected in (('auto-replied', 'unread'), (None, 'replied')):
            mail = EmailMessage()
            if auto:
                mail['Auto-Submitted'] = auto
            self.env['mail.thread']._message_route_process(mail, {
                'references': message.message_id, 'in_reply_to': '', 'email_from': 'R <reader.status@example.com>',
                'message_type': 'email', 'body': 'x', 'author_id': False, 'partner_ids': [], 'subject': 're',
                'message_id': '<%s@x>' % auto},
                [('mailing.contact', self.contact.id, {}, self.env.uid, None)])
            self.assertEqual(self._state(), expected)

    def test_one_picture_per_recipient_and_none_on_a_shared_copy(self):
        first = self.contact._nc_recipient_partner(self.contact.email_normalized)
        second = self.quiet._nc_recipient_partner(self.quiet.email_normalized)
        _message, sent = self._individual(partners=first | second)
        body = next(m['body'] for m in sent if 'reader.status' in str(m['email_to']).lower())
        self._open(body)
        self.assertEqual((self._state(), self._state(self.quiet)), ('read', 'unread'))
        # one copy to two addresses: who opened it cannot be known, so it is never called unread
        mail = self.env['mail.mail'].create({
            'subject': 's', 'body_html': '<p>x</p>', 'model': 'mailing.contact', 'res_id': self.contact.id,
            'email_from': 'me@example.com',
            'message_type': 'email_outgoing', 'email_to': 'reader.status@example.com, quiet.status@example.com'})
        values = mail._prepare_outgoing_list()
        self.assertNotIn('/mail/track/', str(values[0]['body']))
        self.env['nc.email.track'].search([('mail_mail_id_int', '=', mail.id)]).write(
            {'sent_datetime': '2030-01-01 10:00:00'})
        self.assertEqual((self._state(), self._state(self.quiet)), ('sent', 'sent'))

    def test_other_application_emails_are_untouched(self):
        mail = self.env['mail.mail'].create({
            'subject': 'Invoice', 'body_html': '<p>x</p>', 'model': 'res.users', 'res_id': self.env.uid,
            'email_from': 'me@example.com', 'email_to': 'reader.status@example.com'})
        self.assertNotIn('/mail/track/', str(mail._prepare_outgoing_list()[0]['body']))
        self.assertFalse(self.env['nc.email.track'].search([('mail_mail_id_int', '=', mail.id)]))

    # ------------------------------------------------------------------ list, filters, rights
    def test_columns_and_filters(self):
        self._campaign()
        Contact = self.env['mailing.contact']
        root = etree.fromstring(Contact.get_views([(False, 'list')])['views']['list']['arch'])
        names = [n.get('name') for n in root if n.tag == 'field']
        at = names.index('nc_whatsapp')
        self.assertEqual(names[at + 1], 'nc_email_state')
        self.assertLess(at, names.index('nc_linkedin'))
        self.assertEqual(root.find(".//field[@name='nc_email_state']").get('optional'), 'show')
        both = [('id', 'in', (self.contact | self.quiet).ids)]
        self.assertEqual(Contact.search(both + [('nc_email_state', '=', 'unread')]), self.contact)
        self.assertEqual(Contact.search(both + [('nc_email_state', '=', False)]), self.quiet)
        self.assertEqual(Contact.search(both + [('nc_email_state', '!=', False)]), self.contact)
        self.assertEqual(Contact.search(both + [('nc_email_state', '!=', 'unread')]), self.quiet)
        self.assertFalse(Contact.search(both + [('nc_email_state', 'in', ('read', 'replied'))]))

    def test_a_marketing_user_reads_the_column_not_the_rows(self):
        self._individual()
        user = self.env['res.users'].create({
            'name': 'Status Marketer', 'login': 'status_marketer', 'email': 'sm@example.com',
            'group_ids': [Command.set([self.env.ref('base.group_user').id,
                                       self.env.ref('mass_mailing.group_mass_mailing_user').id])]})
        values = self.contact.with_user(user).read(['nc_email_state'])[0]
        self.assertEqual(values['nc_email_state'], 'unread')
        self.assertFalse(self.env['nc.email.track'].with_user(user).has_access('read'))
