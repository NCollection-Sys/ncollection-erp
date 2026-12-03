# -*- coding: utf-8 -*-
"""R02 (Last Activity = the contact's own chatter) and R03 (every outgoing server is its own sending configuration).

Nothing is delivered: the servers point at smtp.invalid and no mail queue is processed."""
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLastActivity(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.contact = cls.env['mailing.contact'].create({'name': 'La Contact', 'email': 'la.contact@ex.test'})
        cls.partner = cls.env['res.partner'].create({'name': 'La', 'email': 'la.contact@ex.test'})

    def test_note_then_sent_email_shows_type_and_description(self):
        note = self.contact.message_post(body='first note', message_type='comment', subtype_xmlid='mail.mt_note')
        self.assertEqual((self.contact.nc_last_activity_type, self.contact.nc_last_message_id), ('note', note))
        self.assertEqual(self.contact.nc_last_activity_display, 'Note: first note')
        # the composer's auto-subject is the record name: the body is the description, never the name
        sent = self.contact.message_post(body='Hello', subject=self.contact.name, partner_ids=self.partner.ids,
                                         message_type='comment', subtype_xmlid='mail.mt_comment')
        self.assertEqual(self.contact.nc_last_message_id, sent)
        self.assertEqual(self.contact.nc_last_activity_display, 'E-mail sent: Hello')

    def test_future_activity_does_not_count_and_delete_recomputes(self):
        note = self.contact.message_post(body='kept', message_type='comment', subtype_xmlid='mail.mt_note')
        self.contact.activity_schedule('mail.mail_activity_data_todo', summary='Later')
        self.assertEqual(self.contact.nc_last_message_id, note)          # a planned activity is not activity yet
        later = self.contact.message_post(body='gone', message_type='comment', subtype_xmlid='mail.mt_note')
        self.assertEqual(self.contact.nc_last_message_id, later)
        later.unlink()
        self.assertEqual(self.contact.nc_last_message_id, note)

    def test_same_date_tie_breaks_on_the_latest_id(self):
        first = self.contact.message_post(body='a', message_type='comment', subtype_xmlid='mail.mt_note')
        second = self.contact.message_post(body='b', message_type='comment', subtype_xmlid='mail.mt_note')
        (first | second).write({'date': '2026-01-01 10:00:00'})
        self.assertEqual(self.contact.nc_last_message_id, second)

    def test_recompute_is_idempotent_and_open_targets_the_message(self):
        msg = self.contact.message_post(body='x', message_type='comment', subtype_xmlid='mail.mt_note')
        self.assertEqual(self.contact._nc_recompute_last_activity(), 0)
        action = self.contact.action_nc_open_last_activity()
        self.assertEqual(action['type'], 'ir.actions.act_url')
        self.assertIn('/odoo/mailing.contact/%d' % self.contact.id, action['url'])
        self.assertIn('highlight_message_id=%d' % msg.id, action['url'])

    def test_sort_and_filter_are_server_side(self):
        self.contact.message_post(body='n', message_type='comment', subtype_xmlid='mail.mt_note')
        found = self.env['mailing.contact'].search([('nc_last_activity_type', '=', 'note'),
                                                    ('id', '=', self.contact.id)], order='nc_last_activity_date desc')
        self.assertEqual(found, self.contact)


@tagged('post_install', '-at_install')
class TestSendingConfigurations(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Server = cls.env['ir.mail_server']
        cls.a = Server.create({'name': 'Server A', 'smtp_host': 'smtp-a.invalid', 'from_filter': 'same@ex.test'})
        cls.b = Server.create({'name': 'Server B', 'smtp_host': 'smtp-b.invalid', 'from_filter': 'same@ex.test'})
        cls.c = Server.create({'name': 'Server C', 'smtp_host': 'smtp-c.invalid', 'from_filter': 'other@ex.test'})
        cls.model = cls.env.ref('mass_mailing.model_mailing_list').id

    def _key(self, server):
        return 'srv_%d' % server.id

    def test_same_address_on_two_servers_is_two_distinguishable_options(self):
        options = dict(self.env['ncollection.mail.sender']._nc_selection())
        self.assertIn(self._key(self.a), options)
        self.assertIn(self._key(self.b), options)
        self.assertNotEqual(options[self._key(self.a)], options[self._key(self.b)])
        self.assertIn('Server B', options[self._key(self.b)])

    def test_default_b_preselected_switch_persists(self):
        settings = self.env['res.config.settings'].create({'nc_default_sender': self._key(self.b)})
        settings.execute()
        mailing = self.env['mailing.mailing'].create({'subject': 'M', 'mailing_model_id': self.model})
        self.assertEqual((mailing.nc_sender, mailing.mail_server_id), (self._key(self.b), self.b))
        mailing.nc_sender = self._key(self.a)
        mailing.invalidate_recordset()
        self.assertEqual((mailing.mail_server_id, mailing.email_from), (self.a, 'same@ex.test'))
        self.assertEqual(self.env['res.config.settings'].create({}).nc_default_sender, self._key(self.b))

    def test_archived_server_blocks_the_send_without_switching(self):
        mailing = self.env['mailing.mailing'].create({'subject': 'Q', 'mailing_model_id': self.model,
                                                      'nc_sender': self._key(self.c)})
        mailing.write({'state': 'in_queue'})
        # Odoo refuses to archive a server a mailing uses; the server can still vanish underneath (another
        # transaction, a data import): archived directly, as that would leave it
        self.env.cr.execute('UPDATE ir_mail_server SET active = false WHERE id = %s', [self.c.id])
        self.env.invalidate_all()
        mailing._action_send_mail()
        self.assertEqual(mailing.state, 'draft')
        self.assertEqual(mailing.mail_server_id, self.c)                 # never moved to another server
        self.assertIn('No other server was used', mailing.message_ids[:1].body)

    def test_unknown_configuration_is_refused(self):
        with self.assertRaises(ValidationError):
            self.env['mailing.mailing'].create({'subject': 'X', 'mailing_model_id': self.model,
                                                'nc_sender': 'srv_999999'})

    def test_a_mailing_leaves_through_its_own_server_not_the_default(self):
        # the workspace default is B; a mailing that chose A must render its mails on A, with A's From
        settings = self.env['res.config.settings'].create({'nc_default_sender': self._key(self.b)})
        settings.execute()
        contact_list = self.env['mailing.list'].create({'name': 'Route list'})
        self.env['mailing.contact'].create({'name': 'R', 'email': 'route@ex.test',
                                            'list_ids': [(6, 0, contact_list.ids)]})
        for server, address in ((self.a, 'same@ex.test'), (self.c, 'other@ex.test')):
            mailing = self.env['mailing.mailing'].create({
                'subject': 'Route %s' % server.name, 'body_html': '<p>x</p>', 'mailing_model_id': self.model,
                'contact_list_ids': [(6, 0, contact_list.ids)], 'nc_sender': self._key(server)})
            mailing.action_put_in_queue()
            mailing._action_send_mail()
            mails = self.env['mail.mail'].sudo().search([('mailing_id', '=', mailing.id)])
            self.assertTrue(mails)
            self.assertEqual(set(mails.mapped('mail_server_id')), {server})
            self.assertEqual(set(mails.mapped('email_from')), {address})
