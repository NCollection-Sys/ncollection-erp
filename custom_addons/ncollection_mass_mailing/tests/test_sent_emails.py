# -*- coding: utf-8 -*-
"""The dashboard's figures and the e-mails behind them are one set: the number on a card is the number of e-mails it
opens, individual e-mails included, and each e-mail shows its content and its status."""
from datetime import timedelta

from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.mail.tests.common import MailCommon

TODAY = {'period': 'today'}


@tagged('post_install', '-at_install')
class TestSentEmails(MailCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.list = cls.env['mailing.list'].create({'name': 'Sent set'})
        cls.contacts = cls.env['mailing.contact'].create([
            {'name': 'Sent %s' % n, 'email': '%s.sent@example.com' % n, 'list_ids': [Command.link(cls.list.id)]}
            for n in ('ann', 'bob', 'cid')])
        cls.marketer = cls.env['res.users'].create({
            'name': 'Sent Marketer', 'login': 'sent_marketer', 'email': 'sent@example.com',
            'group_ids': [Command.set([cls.env.ref('base.group_user').id,
                                       cls.env.ref('mass_mailing.group_mass_mailing_user').id])]})
        cls.Dashboard = cls.env['ncollection.marketing.dashboard'].with_user(cls.marketer)

    def _campaign(self):
        mailing = self.env['mailing.mailing'].create({
            'name': 'M', 'subject': 'Sent set offer', 'mailing_type': 'mail',
            'body_html': '<p>Hello <t t-out="object.name"/></p><img src="https://elsewhere.example.com/a.png"/>',
            'mailing_model_id': self.env['ir.model']._get('mailing.list').id,
            'contact_list_ids': [Command.set(self.list.ids)]})
        with self.mock_mail_gateway():
            mailing.action_send_mail()
        return mailing.mailing_trace_ids.sorted('email')

    def _individual(self, contact, subject='Sent set personal', partners=None):
        partners = partners or contact._nc_recipient_partner(contact.email_normalized)
        with self.mock_mail_gateway():
            return contact.message_post(body='A personal word', subject=subject, message_type='comment',
                                        subtype_xmlid='mail.mt_comment', partner_ids=partners.ids)

    def _kpis(self, **filters):
        return self.Dashboard.nc_dashboard_data(dict(TODAY, **filters))['kpis']

    def _list(self, status='sent', **kw):
        filters = dict(TODAY, **kw.pop('filters', {}))
        return self.Dashboard.nc_sent_emails(filters, status=status, **kw)

    def _track(self, message):
        return self.env['nc.email.track'].search([('message_id', '=', message.message_id)])

    # ------------------------------------------------------------------ one set
    def test_every_card_counts_the_emails_it_opens(self):
        before = self._kpis()
        traces = self._campaign()
        opened, bounced = self._individual(self.contacts[0]), self._individual(self.contacts[1])
        old = self._individual(self.contacts[2])
        traces[0].set_opened()
        traces[0].set_clicked()
        traces[1].set_bounced()
        self._track(opened)._nc_set_opened()
        bounced.sudo().notification_ids.write({'notification_status': 'bounce'})
        self._track(old).tracked = False                   # sent before the tracking existed
        k = self._kpis()
        gained = {key: (k[key] or 0) - (before[key] or 0) for key in (
            'sent', 'delivered', 'opened', 'clicked', 'bounced', 'campaign_sent', 'individual_sent', 'open_unknown')}
        self.assertEqual(gained, {'sent': 6, 'delivered': 4, 'opened': 2, 'clicked': 1, 'bounced': 2,
                                  'campaign_sent': 3, 'individual_sent': 3, 'open_unknown': 1})
        for status, key in (('sent', 'sent'), ('delivered', 'delivered'), ('opened', 'opened'),
                            ('clicked', 'clicked'), ('bounced', 'bounced'), ('failed', 'failed'),
                            ('unknown', 'open_unknown'), ('replied', 'replied')):
            self.assertEqual(self._list(status)['total'], k[key], status)
        for source, key in (('campaign', 'campaign_sent'), ('individual', 'individual_sent')):
            self.assertEqual(self._list(filters={'email_source': source})['total'], k[key])
            self.assertEqual(self._kpis(email_source=source)['sent'], k[key])

    def test_rates_leave_out_what_cannot_be_known(self):
        message = self._individual(self.contacts[0])
        second = self._individual(self.contacts[1])
        old = self._individual(self.contacts[2])
        self._track(message)._nc_set_opened()
        self._track(old).tracked = False
        (message | second | old).sudo().write({'date': '2001-03-04 10:00:00'})     # a day of their own
        k = self._kpis(period='custom', date_from='2001-03-04', date_to='2001-03-04', email_source='individual')
        self.assertEqual((k['sent'], k['delivered'], k['opened'], k['open_unknown']), (3, 3, 1, 1))
        self.assertEqual((k['delivery_rate'], k['open_rate']), (100.0, 50.0))
        self.assertIsNone(k['clicked'], 'nothing can be recorded: never shown as 0')
        self.assertIsNone(k['click_rate'])

    def test_a_campaign_filter_leaves_campaign_emails_only(self):
        traces = self._campaign()
        self._individual(self.contacts[0])
        only = {'mailing_ids': traces.mass_mailing_id.ids}
        k = self._kpis(**only)
        self.assertEqual((k['sent'], k['individual_sent'], self._list(filters=only)['total']), (3, 0, 3))
        self.assertEqual(self._kpis(email_source='individual', **only)['sent'], 0)

    def test_the_line_of_every_card_adds_up_to_its_figure(self):
        """One point per day / week / month of the period, 0 where nothing happened: never a gap closed up."""
        self._campaign()
        self._individual(self.contacts[0])
        cases = (('last_30', 'day', 30), ('last_30', 'week', (5, 6)), ('this_year', 'month', None))
        for period, group, points in cases:
            data = self.Dashboard.nc_dashboard_data({'period': period, 'group': group})
            trend = data['trend']
            for key in ('sent', 'delivered', 'opened', 'clicked', 'bounced', 'unsubscribed'):
                self.assertEqual(sum(trend[key]), data['kpis'][key] or 0, (period, group, key))
                self.assertEqual(len(trend[key]), len(trend['sent']))
            if points:
                self.assertIn(len(trend['sent']), points if isinstance(points, tuple) else (points,))
            else:
                self.assertEqual(len(trend['sent']), int(data['filters']['date_to'][5:7]))

    def test_the_mailing_lists_page_shows_the_contacts_once(self):
        arch = self.env['mailing.list'].get_view(view_type='kanban')['arch']
        card = etree.fromstring(arch).find('.//t[@t-name="card"]')
        again = card.find('.//a[@name="action_view_contacts_email"]')
        self.assertEqual(again.get('invisible'), '1')
        self.assertTrue(card.findall('.//button[@name="action_view_contacts"]'))
        self.assertIn('o_nc_list_band', card.find('div/div').get('class'))

    def test_an_email_to_two_people_is_one_email(self):
        partners = self.contacts[0]._nc_recipient_partner(self.contacts[0].email_normalized)
        partners |= self.contacts[1]._nc_recipient_partner(self.contacts[1].email_normalized)
        before = self._kpis()['sent']
        message = self._individual(self.contacts[0], subject='To both', partners=partners)
        self.assertEqual(self._kpis()['sent'], before + 1)
        self._track(message).filtered(lambda t: t.email.startswith('bob'))._nc_set_opened()
        data = self.Dashboard.nc_dashboard_data(TODAY)
        self.assertIn('bob.sent@example.com', {r['email'] for r in data['engaged_people']})
        self.assertNotIn('ann.sent@example.com', {r['email'] for r in data['engaged_people']})
        email = self.Dashboard.nc_sent_email('m:%d' % message.id)
        self.assertEqual({r['email']: r['state'] for r in email['recipients']},
                         {'ann.sent@example.com': 'unread', 'bob.sent@example.com': 'read'})

    # ------------------------------------------------------------------ the list
    def test_search_and_pages(self):
        self._campaign()
        self._individual(self.contacts[0], subject='100% wool_rug')
        self.assertEqual(self._list(search='100% wool_')['total'], 1)
        self.assertEqual(self._list(search='100%_wool')['total'], 0, 'the text is searched, not a pattern')
        self.assertEqual(self._list(search='bob.sent@')['total'], 1)
        self.assertGreaterEqual(self._list(search='Sent cid')['total'], 1)
        total = self._list()['total']
        first, rest = self._list(limit=2)['rows'], self._list(offset=2, limit=200)['rows']
        self.assertEqual(len({r['key'] for r in first + rest}), total)
        self.assertEqual(self._list(status="sent' OR 1=1")['status'], 'sent')

    # ------------------------------------------------------------------ one e-mail
    def test_content_and_status_of_a_campaign_email(self):
        trace = self._campaign()[0]
        trace.set_opened()
        trace.set_clicked()
        trace.sudo().mail_mail_id = False                  # Odoo deletes the queued mail after sending
        email = self.Dashboard.nc_sent_email('t:%d' % trace.id)
        self.assertIn('Hello Sent ann', email['body'])
        self.assertIn('data-nc-remote-src="https://elsewhere.example.com/a.png"', email['body'])
        self.assertEqual((email['subject'], email['to']), ('Sent set offer', 'ann.sent@example.com'))
        self.assertEqual(email['campaign']['id'], trace.mass_mailing_id.id)
        status = email['recipients'][0]
        self.assertEqual(status['state'], 'read')
        self.assertTrue(status['sent_on'] and status['opened_on'] and status['clicked_on'])
        self.assertFalse(status['replied_on'])

    def test_content_and_status_of_an_individual_email(self):
        message = self._individual(self.contacts[0])
        email = self.Dashboard.nc_sent_email('m:%d' % message.id)
        self.assertIn('A personal word', email['body'])
        self.assertEqual([(r['email'], r['state']) for r in email['recipients']], [('ann.sent@example.com', 'unread')])
        message.sudo().notification_ids.write({'notification_status': 'bounce', 'failure_reason': 'No such user'})
        status = self.Dashboard.nc_sent_email('m:%d' % message.id)['recipients'][0]
        self.assertEqual((status['state'], status['reason']), ('failed', 'No such user'))

    # ------------------------------------------------------------------ rights
    def test_rights(self):
        note = self.contacts[0].message_post(body='internal', message_type='comment', subtype_xmlid='mail.mt_note')
        for key in ('m:%d' % note.id, 'm:999999999', 'x:1', 't:', '', 'm:1 OR 1=1'):
            with self.assertRaises(UserError, msg=key):
                self.Dashboard.nc_sent_email(key)
        plain = self.env['res.users'].create({'name': 'Plain', 'login': 'sent_plain', 'email': 'p@example.com',
                                              'group_ids': [Command.set(self.env.ref('base.group_user').ids)]})
        message = self._individual(self.contacts[0])
        for call in (lambda d: d.nc_sent_emails(), lambda d: d.nc_sent_email('m:%d' % message.id)):
            with self.assertRaises(AccessError):
                call(self.env['ncollection.marketing.dashboard'].with_user(plain))

    def test_an_email_on_a_record_the_user_may_not_read(self):
        """Counted (it was sent), but neither its subject nor its content is given."""
        company = self.env['res.company'].create({'name': 'Sent other company'})
        partner = self.env['res.partner'].create({'name': 'Hidden', 'email': 'hidden.sent@example.com'})
        with self.mock_mail_gateway():
            message = partner.message_post(body='secret', subject='Secret subject', message_type='comment',
                                           subtype_xmlid='mail.mt_comment', partner_ids=partner.ids)
        self.env.flush_all()
        partner.company_id = company
        row = next(r for r in self._list(limit=200)['rows'] if r['key'] == 'm:%d' % message.id)
        self.assertNotIn('Secret', row['subject'])
        with self.assertRaises(AccessError):
            self.Dashboard.nc_sent_email(row['key'])

    # ------------------------------------------------------------------ mailing lists
    def test_a_mailing_list_counts_every_email_of_its_contacts(self):
        other = self.env['mailing.list'].create({'name': 'Other', 'contact_ids': [Command.link(self.contacts[0].id)]})
        alone = self.env['mailing.list'].create({'name': 'Nobody'})
        self._campaign()
        self._individual(self.contacts[0])
        returned = self._individual(self.contacts[1])
        lists = (self.list | other | alone).with_user(self.marketer)
        self.assertEqual(lists.mapped('nc_email_count'), [5, 2, 0])
        self.assertEqual(self.list.mailing_count, 1)
        for one, count in zip(lists, (5, 2, 0)):
            opened = one.action_nc_view_emails()['context']['nc_sent']
            self.assertEqual(self.Dashboard.nc_sent_emails(opened['filters'], status=opened['status'])['total'], count)
        # the dashboard's list filter and its table say the same
        self.assertEqual(self._kpis(list_ids=other.ids)['sent'], 2)
        data = self.Dashboard.nc_dashboard_data(dict(TODAY, list_ids=lists.ids))
        table = {r['id']: r['sent'] for r in data['lists']}
        self.assertEqual(table, dict(zip(lists.ids, (5, 2, 0))))
        # an individual e-mail that came back is in the bounce rate, and the click opens that contact
        self.assertEqual(self.list.contact_pct_bounce, 0)
        self._track(returned).write({'failed': True, 'sent_datetime': fields.Datetime.now() + timedelta(minutes=1)})
        self.env.invalidate_all()
        self.assertAlmostEqual(self.list.contact_pct_bounce, 100 / 3, 2)
        self.assertEqual(other.contact_pct_bounce, 0)
        self.assertEqual(self.env['mailing.contact'].search(self.list.action_view_contacts_bouncing()['domain']),
                         self.contacts[1])
