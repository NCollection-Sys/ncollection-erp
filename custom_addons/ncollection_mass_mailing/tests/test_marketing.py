# -*- coding: utf-8 -*-
"""Campaign audience (lists + include - exclude, Odoo's own sending rules), Import from Contacts, and the dashboard.

The "send" here is Odoo's own action_send_mail inside the test transaction: it renders the mailing and creates the
queued mail.mail and mailing.trace rows, which is exactly the recipient resolution, but nothing is delivered (mail
goes out only from the queue cron, never run here) and the transaction is rolled back."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestMarketing(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.marketer = new_test_user(cls.env, login='nc_marketer',
                                     groups='base.group_user,mass_mailing.group_mass_mailing_user')
        cls.outsider = new_test_user(cls.env, login='nc_outsider', groups='base.group_user')
        Contact = cls.env['mailing.contact']
        cls.list_a = cls.env['mailing.list'].create({'name': 'NC List A'})
        cls.list_b = cls.env['mailing.list'].create({'name': 'NC List B'})
        cls.list_other = cls.env['mailing.list'].create({'name': 'NC Other List'})
        mk = lambda name, email, lists: Contact.create({  # noqa: E731
            'name': name, 'email': email, 'list_ids': [(6, 0, [lst.id for lst in lists])]})
        cls.ann = mk('Ann', 'ann@nc-test.example', [cls.list_a])
        cls.bob = mk('Bob', 'bob@nc-test.example', [cls.list_a, cls.list_b])          # on two lists: one copy
        cls.cid = mk('Cid', 'cid@nc-test.example', [cls.list_b])
        cls.dup = mk('Ann again', 'ANN@nc-test.example', [cls.list_b])               # same email, other row
        cls.nomail = mk('No Mail', False, [cls.list_a])
        cls.black = mk('Black', 'black@nc-test.example', [cls.list_a])
        cls.env['mail.blacklist'].create({'email': 'black@nc-test.example'})
        cls.out = mk('Opted Out', 'out@nc-test.example', [cls.list_a])
        cls.out.subscription_ids.filtered(lambda s: s.list_id == cls.list_a).opt_out = True
        cls.extra = mk('Extra', 'extra@nc-test.example', [cls.list_other])
        cls.extra_out = mk('Extra Out', 'extraout@nc-test.example', [cls.list_other])
        cls.extra_out.subscription_ids.opt_out = True

    def _mailing(self, **vals):
        return self.env['mailing.mailing'].with_user(self.marketer).create(dict({
            'subject': 'NC audience', 'body_html': '<p>Hello</p>', 'mailing_type': 'mail',
            'mailing_model_id': self.env['ir.model']._get_id('mailing.list'),
            'contact_list_ids': [(6, 0, [self.list_a.id, self.list_b.id])]}, **vals))

    def _sent_to(self, mailing):
        mailing.action_send_mail()
        traces = self.env['mailing.trace'].search([('mass_mailing_id', '=', mailing.id)])
        return set(traces.filtered(lambda t: t.trace_status != 'cancel').mapped('res_id'))

    def test_lists_only_resolve_as_odoo_did(self):
        mailing = self._mailing()
        audience = mailing._nc_audience()
        # Ann, Bob (once), Cid; the duplicate email, the blacklisted, the opted-out and the email-less are not sent
        self.assertEqual(set(audience['final_ids']), {self.ann.id, self.bob.id, self.cid.id})
        self.assertEqual(audience['duplicates'], 1)
        self.assertEqual(audience['suppressed'], 3)
        self.assertEqual(self._sent_to(mailing), set(audience['final_ids']))

    def test_include_and_exclude_apply_to_this_mailing_only(self):
        mailing = self._mailing(nc_include_contact_ids=[(6, 0, [self.extra.id, self.extra_out.id])],
                                nc_exclude_contact_ids=[(6, 0, [self.cid.id])])
        audience = mailing._nc_audience()
        self.assertEqual(set(audience['final_ids']), {self.ann.id, self.bob.id, self.extra.id})
        self.assertEqual(audience['added'], 2)
        self.assertEqual(audience['excluded'], 1)
        # an included contact who opted out stays opted out; lists and subscriptions are untouched
        self.assertNotIn(self.extra_out.id, audience['final_ids'])
        self.assertEqual(self.extra.list_ids, self.list_other)
        self.assertIn(self.list_b, self.cid.list_ids)
        self.assertFalse(self.cid.subscription_ids.filtered('opt_out'))
        self.assertEqual(mailing.total, len(self.env['mailing.contact'].search(mailing._get_recipients_domain())))
        self.assertEqual(self._sent_to(mailing), set(audience['final_ids']))

    def test_exclusion_wins_over_inclusion_and_over_a_second_row_of_the_same_email(self):
        mailing = self._mailing(nc_include_contact_ids=[(6, 0, [self.ann.id])],
                                nc_exclude_contact_ids=[(6, 0, [self.ann.id])])
        sent = self._sent_to(mailing)
        self.assertNotIn(self.ann.id, sent)
        self.assertNotIn(self.dup.id, sent)            # the same email through another row is excluded too

    def test_selections_survive_save_and_duplicate(self):
        mailing = self._mailing(nc_include_contact_ids=[(6, 0, [self.extra.id])],
                                nc_exclude_contact_ids=[(6, 0, [self.cid.id])])
        copy = mailing.copy()
        self.assertEqual(copy.nc_include_contact_ids, self.extra)
        self.assertEqual(copy.nc_exclude_contact_ids, self.cid)
        self.assertEqual(set(copy._nc_audience()['final_ids']), set(mailing._nc_audience()['final_ids']))

    def test_the_audience_wizard_adds_from_contacts_without_touching_any_list(self):
        partner = self.env['res.partner'].create({'name': 'From Contacts', 'email': 'fromcontacts@nc-test.example',
                                                  'nc_linkedin': 'fromcontacts'})
        mailing = self._mailing()
        wizard = self.env['ncollection.mailing.audience'].with_user(self.marketer).create({
            'mailing_id': mailing.id, 'mode': 'include', 'partner_ids': [(6, 0, partner.ids)],
            'consent_confirmed': True})
        wizard.action_apply()
        contact = mailing.nc_include_contact_ids
        self.assertEqual(contact.partner_id, partner)
        self.assertFalse(contact.list_ids)
        self.assertEqual(contact.nc_source, 'contacts')
        self.assertEqual(contact.nc_linkedin, 'fromcontacts')       # linked data, live

    def test_import_from_contacts_links_counts_and_never_changes_consent(self):
        partners = self.env['res.partner'].create([
            {'name': 'Imp One', 'email': 'imp1@nc-test.example', 'city': 'Dubai'},
            {'name': 'Imp Bob', 'email': 'bob@nc-test.example'},             # Bob exists, unlinked: linked
            {'name': 'Imp No Email'},
            {'name': 'Imp Black', 'email': 'black@nc-test.example'},
        ])
        wizard = self.env['ncollection.mailing.import.partner'].with_user(self.marketer).create({
            'list_id': self.list_other.id, 'partner_ids': [(6, 0, partners.ids)], 'consent_confirmed': True})
        wizard.action_import()
        self.assertEqual((wizard.result_created, wizard.result_linked, wizard.result_no_email, wizard.result_added),
                         (1, 2, 1, 3))
        self.assertEqual(self.bob.partner_id, partners[1])
        self.assertEqual(self.bob.email, 'bob@nc-test.example')            # its own email kept
        self.assertTrue(self.env['mail.blacklist'].search_count([('email', '=', 'black@nc-test.example')]))
        new = self.env['mailing.contact'].search([('partner_id', '=', partners[0].id)])
        self.assertEqual(new.nc_city, 'Dubai')
        # again: nothing duplicated
        again = self.env['ncollection.mailing.import.partner'].with_user(self.marketer).create({
            'list_id': self.list_other.id, 'partner_ids': [(6, 0, partners.ids)], 'consent_confirmed': True})
        again.action_import()
        self.assertEqual((again.result_created, again.result_added, again.result_already), (0, 0, 3))
        self.assertEqual(self.env['mailing.contact'].search_count([('partner_id', '=', partners[0].id)]), 1)

    def test_the_dashboard_counts_what_was_sent(self):
        mailing = self._mailing()
        mailing.action_send_mail()
        traces = self.env['mailing.trace'].search([('mass_mailing_id', '=', mailing.id)])
        live = traces.filtered(lambda t: t.trace_status != 'cancel')
        live.write({'trace_status': 'sent', 'sent_datetime': '2026-01-01 10:00:00'})
        live[:1].write({'trace_status': 'open', 'open_datetime': '2026-01-01 11:00:00'})
        self.env.flush_all()
        data = self.env['ncollection.marketing.dashboard'].with_user(self.marketer).nc_dashboard_data(
            {'period': 'this_year', 'mailing_ids': [mailing.id]})
        k = data['kpis']
        self.assertEqual(k['sent'], len(live))
        self.assertEqual(k['delivered'], len(live))
        self.assertEqual(k['opened'], 1)
        self.assertEqual(k['delivery_rate'], 100.0)
        self.assertEqual(k['people'], len(set(live.mapped('email'))))
        self.assertEqual(k['cancelled'], len(traces - live))
        row = [c for c in data['campaigns'] if c['id'] == mailing.id][0]
        self.assertEqual((row['sent'], row['opened']), (len(live), 1))

    def test_an_empty_period_reports_no_rate_rather_than_zero(self):
        data = self.env['ncollection.marketing.dashboard'].with_user(self.marketer).nc_dashboard_data(
            {'period': 'custom', 'date_from': '2001-01-01', 'date_to': '2001-01-02'})
        self.assertIsNone(data['kpis']['open_rate'])
        self.assertIsNone(data['kpis']['delivery_rate'])

    def test_only_email_marketing_users_reach_the_dashboard(self):
        with self.assertRaises(AccessError):
            self.env['ncollection.marketing.dashboard'].with_user(self.outsider).nc_dashboard_data({})


@tagged('post_install', '-at_install')
class TestMailingContactNumberImport(TransactionCase):

    def test_import_ignores_brackets_and_invisible_marks(self):
        csv = ('Name,Email,WhatsApp\nWA 1,wa1@example.com,(+1) 305 5550123\n'
               'WA 2,wa2@example.com,(+1) 305 555 0124\u200f\nWA 3,wa3@example.com,\n')
        result = self.env['base_import.import'].create({
            'res_model': 'mailing.contact', 'file': csv.encode(), 'file_name': 'c.csv', 'file_type': 'text/csv',
        }).execute_import(['name', 'email', 'nc_whatsapp'], ['Name', 'Email', 'WhatsApp'],
                          {'has_headers': True, 'quoting': '"', 'separator': ',', 'encoding': 'utf-8'})
        self.assertFalse(result.get('messages'), result.get('messages'))
        contacts = self.env['mailing.contact'].search([('email', '=like', 'wa_@example.com')], order='email')
        self.assertEqual(contacts.mapped('nc_whatsapp'), ['+13055550123', '+13055550124', False])
