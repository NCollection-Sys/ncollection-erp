# -*- coding: utf-8 -*-
"""Requirements 04-10 (after cc4d89f0): the mailing contact as a communication record.

Real paths only: Odoo's own composer (comment mode), Odoo's own mail gateway (message_process) for a reply, Odoo's
own activities. Nothing is delivered: the test outgoing servers point nowhere and mails are never sent."""
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestContactWorkflow(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Server = cls.env['ir.mail_server']
        cls.sales = cls.Server.create({'name': 'Sales test', 'smtp_host': 'smtp.invalid',
                                       'from_filter': 'sales@ex.test'})
        cls.support = cls.Server.create({'name': 'Support test', 'smtp_host': 'smtp.invalid',
                                         'from_filter': 'support@ex.test'})
        cls.contact = cls.env['mailing.contact'].create({'name': 'Wf Contact', 'email': 'wf.contact@ex.test'})

    def _key(self, server):
        return 'srv_%d' % server.id

    def test_send_email_opens_composer_for_this_contact_without_duplicates(self):
        existing = self.env['res.partner'].create({'name': 'Existing', 'email': 'wf.contact@ex.test'})
        action = self.contact.action_nc_send_email()
        self.assertEqual(action['res_model'], 'mail.compose.message')
        self.assertEqual(action['context']['default_partner_ids'], existing.ids)    # the existing Contact, no new one
        # REQ-003: addressed, never linked only because the e-mail matches (linking is an explicit choice)
        self.assertFalse(self.contact.partner_id)
        self.assertEqual(action['context']['default_res_ids'], self.contact.ids)

    def test_send_email_refuses_invalid_and_blacklisted(self):
        bad = self.env['mailing.contact'].create({'name': 'No mail', 'email': 'not-an-email'})
        with self.assertRaises(UserError):
            bad.action_nc_send_email()
        self.env['mail.blacklist'].sudo()._add('wf.contact@ex.test')
        self.contact.invalidate_recordset()
        with self.assertRaises(UserError):
            self.contact.action_nc_send_email()

    def test_sender_sets_server_and_from_and_refuses_spoofing(self):
        mailing = self.env['mailing.mailing'].create({
            'subject': 'S', 'mailing_model_id': self.env.ref('mass_mailing.model_mailing_list').id,
            'nc_sender': self._key(self.support)})
        self.assertEqual((mailing.mail_server_id, mailing.email_from), (self.support, 'support@ex.test'))
        mailing.nc_sender = self._key(self.sales)
        self.assertEqual((mailing.mail_server_id, mailing.email_from), (self.sales, 'sales@ex.test'))
        with self.assertRaises(ValidationError):
            mailing.nc_sender = 'srv_999999'

    def test_default_sender_setting_preselects_new_mailings(self):
        settings = self.env['res.config.settings'].create({'nc_default_sender': self._key(self.sales)})
        settings.execute()
        mailing = self.env['mailing.mailing'].create({
            'subject': 'D', 'mailing_model_id': self.env.ref('mass_mailing.model_mailing_list').id})
        self.assertEqual(mailing.nc_sender, self._key(self.sales))
        self.assertEqual(mailing.mail_server_id, self.sales)

    def test_last_activity_follows_sent_received_and_done(self):
        self.assertEqual(self.contact.nc_last_activity_type, 'created')
        partner = self.env['res.partner'].create({'name': 'Wf', 'email': 'wf.contact@ex.test'})
        sent = self.contact.message_post(body='Hello', subject='Out', partner_ids=partner.ids,
                                         message_type='comment', subtype_xmlid='mail.mt_comment')
        self.assertEqual((self.contact.nc_last_activity_type, self.contact.nc_last_message_id), ('email_out', sent))
        reply = ('From: Wf <wf.contact@ex.test>\r\nTo: catchall@ex.test\r\nSubject: Re: Out\r\n'
                 'Message-ID: <wf-reply-1@ex.test>\r\nIn-Reply-To: %s\r\nReferences: %s\r\n'
                 'Content-Type: text/plain\r\n\r\nThanks\r\n' % (sent.message_id, sent.message_id))
        self.env['mail.thread'].message_process(None, reply)
        incoming = self.env['mail.message'].search([('message_id', '=', '<wf-reply-1@ex.test>')])
        self.assertEqual((incoming.model, incoming.res_id), ('mailing.contact', self.contact.id))
        self.assertEqual(self.contact.nc_last_activity_type, 'email_in')
        feed = self.env['ncollection.marketing.dashboard'].nc_inbox_feed({'kind': 'reply'})
        self.assertIn(incoming.id, [row['id'] for row in feed['rows']])
        activity = self.contact.activity_schedule('mail.mail_activity_data_todo', summary='Call back')
        self.assertTrue(self.contact.activity_ids)
        activity.action_feedback(feedback='done')
        self.assertEqual(self.contact.nc_last_activity_type, 'activity')
        found = self.env['mailing.contact'].search([('nc_last_activity_type', '=', 'activity'),
                                                    ('id', '=', self.contact.id)])
        self.assertEqual(found, self.contact)

    def test_social_profiles_are_the_linked_contacts(self):
        partner = self.env['res.partner'].create({'name': 'Social', 'email': 'social@ex.test'})
        contact = self.env['mailing.contact'].create({'name': 'Social', 'email': 'social@ex.test',
                                                      'partner_id': partner.id})
        contact.nc_tiktok = '@someone'
        contact.invalidate_recordset()
        self.assertEqual(partner.nc_tiktok, 'someone')               # the Contact normalizes, and holds it
        self.assertEqual(contact.nc_tiktok, partner.nc_tiktok)
        self.assertTrue(contact.nc_tiktok_url.startswith('https://www.tiktok.com/@'))
        with self.assertRaises(ValidationError):
            contact.nc_linkedin = 'javascript:alert(1)'
