# -*- coding: utf-8 -*-
"""Consent around inclusion: an unsubscribe from a mailing that reached someone only by inclusion is recorded and
respected by every later inclusion, at send time; no list is joined or left; imports never re-subscribe a refused or
opted-out email; the audience of a sent mailing is locked on the server; A/B sampling is shown."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestConsent(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.marketer = new_test_user(cls.env, login='nc_consent_marketer',
                                     groups='base.group_user,mass_mailing.group_mass_mailing_user')
        Contact = cls.env['mailing.contact']
        cls.list_a = cls.env['mailing.list'].create({'name': 'Consent A'})
        cls.list_b = cls.env['mailing.list'].create({'name': 'Consent B'})
        cls.unrelated = cls.env['mailing.list'].create({'name': 'Consent Unrelated'})
        cls.member = Contact.create({'name': 'Member', 'email': 'member@consent.example',
                                     'list_ids': [(6, 0, cls.list_a.ids)]})
        cls.loner = Contact.create({'name': 'Loner', 'email': 'loner@consent.example'})            # on no list
        cls.multi = Contact.create({'name': 'Multi', 'email': 'multi@consent.example',
                                    'list_ids': [(6, 0, (cls.list_b | cls.unrelated).ids)]})
        cls.twin = Contact.create({'name': 'Loner twin', 'email': 'LONER@consent.example',
                                   'list_ids': [(6, 0, cls.unrelated.ids)]})                     # same email

    def _mailing(self, **vals):
        return self.env['mailing.mailing'].with_user(self.marketer).create(dict({
            'subject': 'Consent', 'body_html': '<p>x</p>', 'mailing_type': 'mail',
            'email_from': 'marketing@consent.example',
            'mailing_model_id': self.env['ir.model']._get_id('mailing.list'),
            'contact_list_ids': [(6, 0, self.list_a.ids)]}, **vals))

    def _sent(self, mailing):
        mailing.action_send_mail()
        traces = self.env['mailing.trace'].search([('mass_mailing_id', '=', mailing.id)])
        return set(traces.filtered(lambda t: t.trace_status != 'cancel').mapped('email'))

    def _unsubscribe(self, mailing, email):
        # the controller's own step, as the unsubscribe link reaches it (token already checked by the route)
        mailing.sudo()._nc_record_refusal(email)
        mailing.sudo().contact_list_ids._update_subscription_from_email(email, opt_out=True)

    def test_an_inclusion_only_recipient_who_unsubscribes_is_never_sent_to_by_inclusion_again(self):
        first = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)])
        self.assertIn('loner@consent.example', self._sent(first))
        self._unsubscribe(first, 'loner@consent.example')
        self.assertTrue(self.loner.nc_marketing_refused)
        self.assertTrue(self.twin.nc_marketing_refused)          # every row of the email
        self.assertFalse(self.loner.list_ids)                     # joined no list
        self.assertEqual(self.twin.list_ids, self.unrelated)      # left no list
        self.assertFalse(self.twin.subscription_ids.filtered('opt_out'))
        second = self._mailing(nc_include_contact_ids=[(6, 0, (self.loner | self.twin).ids)])
        self.assertNotIn('loner@consent.example', self._sent(second))
        self.assertNotIn(self.loner.id, second._nc_audience()['final_ids'])

    def test_a_list_member_who_unsubscribes_follows_odoo_only(self):
        first = self._mailing()
        self._unsubscribe(first, 'member@consent.example')
        self.assertFalse(self.member.nc_marketing_refused)        # reached through the list: Odoo's opt-out
        self.assertTrue(self.member.subscription_ids.filtered(lambda s: s.list_id == self.list_a).opt_out)
        later = self._mailing(contact_list_ids=[(6, 0, self.list_b.ids)],
                              nc_include_contact_ids=[(6, 0, self.member.ids)])
        self.assertNotIn('member@consent.example', self._sent(later))   # included, but opted out of a list

    def test_an_exclusion_does_not_touch_unrelated_lists(self):
        mailing = self._mailing(contact_list_ids=[(6, 0, (self.list_a | self.list_b).ids)],
                                nc_exclude_contact_ids=[(6, 0, self.multi.ids)])
        self.assertNotIn('multi@consent.example', self._sent(mailing))
        other = self._mailing(contact_list_ids=[(6, 0, self.unrelated.ids)])
        self.assertIn('multi@consent.example', self._sent(other))

    def test_an_import_never_resubscribes_a_refused_or_opted_out_email(self):
        first = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)])
        self._sent(first)
        self._unsubscribe(first, 'loner@consent.example')
        partner = self.env['res.partner'].create({'name': 'Loner P', 'email': 'loner@consent.example'})
        wizard = self.env['ncollection.mailing.import.partner'].with_user(self.marketer).create({
            'list_id': self.list_b.id, 'partner_ids': [(6, 0, partner.ids)], 'consent_confirmed': True})
        wizard.action_import()
        self.assertEqual((wizard.result_refused, wizard.result_added), (1, 0))
        self.assertNotIn(self.list_b, self.loner.list_ids | self.twin.list_ids)

    def test_a_blacklisted_email_is_never_sent_to_by_inclusion(self):
        self.env['mail.blacklist'].create({'email': 'loner@consent.example'})
        mailing = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)])
        self.assertNotIn('loner@consent.example', self._sent(mailing))

    def test_a_scheduled_mailing_checks_consent_at_send_time(self):
        mailing = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)], schedule_type='scheduled',
                                schedule_date='2030-01-01 10:00:00')
        mailing.action_put_in_queue()
        self.loner.sudo().write({'nc_marketing_refused': True})   # refused after scheduling (the unsubscribe step)
        self.assertNotIn('loner@consent.example', self._sent(mailing))

    def test_picking_from_contacts_needs_a_consent_confirmation(self):
        partner = self.env['res.partner'].create({'name': 'Fresh', 'email': 'fresh@consent.example'})
        mailing = self._mailing()
        wizard = self.env['ncollection.mailing.audience'].with_user(self.marketer).create({
            'mailing_id': mailing.id, 'mode': 'include', 'partner_ids': [(6, 0, partner.ids)]})
        with self.assertRaises(UserError):
            wizard.action_apply()

    def test_the_audience_of_a_sent_mailing_is_locked_on_the_server(self):
        mailing = self._mailing()
        mailing.action_send_mail()
        mailing.state = 'done'
        with self.assertRaises(UserError):
            mailing.with_user(self.marketer).write({'nc_include_contact_ids': [(4, self.loner.id)]})

    def test_an_ab_test_sample_is_odoo_own_and_the_winner_skips_what_the_test_mailed(self):
        many = self.env['mailing.contact'].create([
            {'name': 'AB %d' % i, 'email': 'ab%d@consent.example' % i, 'list_ids': [(6, 0, self.list_a.ids)]}
            for i in range(10)])
        mailing = self._mailing(ab_testing_enabled=True, ab_testing_pc=30,
                                nc_exclude_contact_ids=[(6, 0, many[:1].ids)])
        audience = mailing._nc_audience()
        # the very number Odoo itself picks (raw recipient count of the domain, then the campaign's leftovers)
        self.assertEqual(audience['sample'], len(mailing._get_recipients()))
        self.assertEqual(audience['sample'], 3)                  # member + 9 not excluded = 10 -> 30 %
        mailing.action_send_mail()
        tested = set(self.env['mailing.trace'].search([('mass_mailing_id', '=', mailing.id)]).mapped('res_id'))
        self.assertEqual(len(tested), 3)
        self.assertNotIn(many[0].id, tested)
        # Odoo's own winner step: a copy (keeps the selections), queued to the contacts not mailed yet
        mailing.action_select_as_winner()
        winner = mailing.campaign_id.ab_testing_winner_mailing_id
        self.assertTrue(winner.ab_testing_is_winner_mailing)
        self.assertEqual(winner.nc_exclude_contact_ids, many[:1])
        final = winner._nc_audience()
        self.assertFalse(final['sample'])
        self.assertEqual(final['already'], 3)
        self.assertEqual(set(final['final_ids']), set(winner._get_remaining_recipients()))
        self.assertNotIn(many[0].id, final['final_ids'])
        self.assertFalse(tested & set(final['final_ids']))

    def test_a_marketing_user_cannot_clear_or_forge_a_refusal(self):
        self.loner.sudo().write({'nc_marketing_refused': True})
        mine = self.loner.with_user(self.marketer)
        with self.assertRaises(AccessError):
            mine.write({'nc_marketing_refused': False})
        with self.assertRaises(AccessError):
            mine.write({'nc_marketing_refused_date': False})
        self.assertTrue(self.loner.nc_marketing_refused)
        forged = self.env['mailing.contact'].with_user(self.marketer).create(
            {'name': 'Forged', 'email': 'forged@consent.example', 'nc_marketing_refused': True})
        self.assertFalse(forged.nc_marketing_refused)
        mine.write({'name': 'Loner renamed'})                     # every other field stays editable
        self.assertEqual(self.loner.name, 'Loner renamed')

    def test_import_from_contacts_needs_a_consent_confirmation(self):
        partner = self.env['res.partner'].create({'name': 'Fresh Import', 'email': 'fresh.import@consent.example'})
        wizard = self.env['ncollection.mailing.import.partner'].with_user(self.marketer).create({
            'list_id': self.list_b.id, 'partner_ids': [(6, 0, partner.ids)]})
        with self.assertRaises(UserError):
            wizard.action_import()
        self.assertFalse(self.env['mailing.contact'].search_count([('partner_id', '=', partner.id)]))

    def test_a_refusal_cannot_be_escaped_by_deleting_or_readdressing_the_contact(self):
        self.loner.sudo().write({'nc_marketing_refused': True})
        mine = self.loner.with_user(self.marketer)
        with self.assertRaises(AccessError):
            mine.unlink()
        with self.assertRaises(AccessError):
            mine.write({'email': 'other@consent.example'})
        self.assertTrue(self.loner.exists())
        # a new row with the same email is still refused by inclusion (matched by email)
        fresh = self.env['mailing.contact'].with_user(self.marketer).create(
            {'name': 'Loner again', 'email': 'loner@consent.example'})
        mailing = self._mailing(nc_include_contact_ids=[(6, 0, fresh.ids)])
        self.assertNotIn(fresh.id, mailing._nc_audience()['final_ids'])
        self.assertNotIn('loner@consent.example', self._sent(mailing))

    # ---------------------------------------------------------------- a refusal is not bypassed through another path
    def _refuse_in_the_past(self, mailing, email):
        self._unsubscribe(mailing, email)
        # in a real run the refusal and a later list addition are separate transactions; inside one test they share
        # the transaction's clock, so the refusal is dated before the addition explicitly
        self.env['mailing.contact'].search([('email_normalized', '=', email)]).write(
            {'nc_marketing_refused_date': '2020-01-01 00:00:00'})

    def test_a_refused_person_added_to_a_list_later_is_not_sent_to(self):
        first = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)])
        self._sent(first)
        self._refuse_in_the_past(first, 'loner@consent.example')
        self.loner.write({'list_ids': [(4, self.list_b.id)]})               # a marketer adds them to a list
        later = self._mailing(contact_list_ids=[(6, 0, self.list_b.ids)])
        self.assertNotIn('loner@consent.example', self._sent(later))
        self.assertNotIn(self.loner.id, later._nc_audience()['final_ids'])

    def test_a_new_row_with_a_refused_address_is_not_sent_to(self):
        first = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)])
        self._sent(first)
        self._refuse_in_the_past(first, 'loner@consent.example')
        self.env['mailing.contact'].with_user(self.marketer).create({
            'name': 'Loner again', 'email': 'loner@consent.example', 'list_ids': [(6, 0, self.list_b.ids)]})
        later = self._mailing(contact_list_ids=[(6, 0, self.list_b.ids)])
        self.assertNotIn('loner@consent.example', self._sent(later))

    def test_a_list_the_person_was_on_before_refusing_keeps_odoo_per_list_consent(self):
        first = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)])
        self._sent(first)
        self._refuse_in_the_past(first, 'loner@consent.example')
        # the twin (same email) was subscribed to the unrelated list BEFORE the refusal: no global opt-out invented
        self.env.cr.execute("UPDATE mailing_subscription SET create_date = '2019-01-01' WHERE contact_id = %s",
                            [self.twin.id])
        self.env['mailing.subscription'].invalidate_model(['create_date'])
        later = self._mailing(contact_list_ids=[(6, 0, self.unrelated.ids)])
        self.assertIn('loner@consent.example', self._sent(later))

    def test_a_mailing_on_another_model_leaves_out_every_refused_email(self):
        first = self._mailing(nc_include_contact_ids=[(6, 0, self.loner.ids)])
        self._sent(first)
        self._refuse_in_the_past(first, 'loner@consent.example')
        partner = self.env['res.partner'].create({'name': 'Loner partner', 'email': 'loner@consent.example'})
        other = self.env['mailing.mailing'].with_user(self.marketer).create({
            'subject': 'Partners', 'body_html': '<p>x</p>', 'mailing_type': 'mail',
            'email_from': 'marketing@consent.example',
            'mailing_model_id': self.env['ir.model']._get_id('res.partner'),
            'mailing_domain': repr([('id', '=', partner.id)])})
        other.action_send_mail()
        traces = self.env['mailing.trace'].search([('mass_mailing_id', '=', other.id)])
        self.assertFalse(traces.filtered(lambda t: t.trace_status != 'cancel'))
