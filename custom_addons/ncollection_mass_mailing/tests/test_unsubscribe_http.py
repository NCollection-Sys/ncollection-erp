# -*- coding: utf-8 -*-
"""The REAL unsubscribe routes (the link in the email and the one-click header), with Odoo's own token: a person
reached only by inclusion is recorded as refused, a list member follows Odoo only, a forged token changes nothing."""
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestUnsubscribeRoutes(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Contact = cls.env['mailing.contact']
        cls.list_a = cls.env['mailing.list'].create({'name': 'Route List'})
        cls.member = Contact.create({'name': 'Route Member', 'email': 'member@route.example',
                                     'list_ids': [(6, 0, cls.list_a.ids)]})
        cls.loner = Contact.create({'name': 'Route Loner', 'email': 'loner@route.example'})
        cls.mailing = cls.env['mailing.mailing'].create({
            'subject': 'Route', 'body_html': '<p>x</p>', 'mailing_type': 'mail',
            'email_from': 'marketing@route.example',
            'mailing_model_id': cls.env['ir.model']._get_id('mailing.list'),
            'contact_list_ids': [(6, 0, cls.list_a.ids)],
            'nc_include_contact_ids': [(6, 0, cls.loner.ids)]})

    def _link(self, contact, token=None):
        token = token or self.mailing._generate_mailing_recipient_token(contact.id, contact.email)
        return '/mailing/%s/unsubscribe?document_id=%s&email=%s&hash_token=%s' % (
            self.mailing.id, contact.id, contact.email, token)

    def test_the_email_link_records_the_refusal_of_an_inclusion_only_person(self):
        response = self.url_open(self._link(self.loner))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.loner.nc_marketing_refused)
        self.assertFalse(self.loner.list_ids)                       # joined no list
        self.assertIn('loner@route.example', self.mailing._get_opt_out_list())

    def test_one_click_records_the_refusal(self):
        url = self.mailing._get_unsubscribe_oneclick_url(self.loner.email, self.loner.id)
        response = self.url_open(url, data={'List-Unsubscribe': 'One-Click'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.loner.nc_marketing_refused)

    def test_a_list_member_follows_odoo_only(self):
        self.assertEqual(self.url_open(self._link(self.member)).status_code, 200)
        self.assertTrue(self.member.subscription_ids.filtered(lambda s: s.list_id == self.list_a).opt_out)
        self.assertFalse(self.member.nc_marketing_refused)          # on a list: Odoo's opt-out is the record

    def test_a_forged_token_changes_nothing(self):
        response = self.url_open(self._link(self.loner, token='forged'))
        self.assertNotEqual(response.status_code, 200)
        self.assertFalse(self.loner.nc_marketing_refused)
