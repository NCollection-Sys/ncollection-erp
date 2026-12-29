# -*- coding: utf-8 -*-
"""One contact in Contacts and in Email Marketing: one form, one history, one set of details."""
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.mail.tests.common import MailCommon


@tagged('post_install', '-at_install')
class TestOneContact(MailCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mlist, cls.other_list = cls.env['mailing.list'].create([{'name': 'One A'}, {'name': 'One B'}])
        cls.partners = cls.env['res.partner'].create([
            {'name': 'One %s' % n, 'email': '%s.one@example.com' % n,
             'nc_mailing_list_ids': [Command.set(cls.mlist.ids)]} for n in ('ann', 'bob')])
        cls.ann, cls.bob = cls.partners
        cls.contact, cls.contact_bob = (cls._contact_of(p) for p in cls.partners)
        groups = cls.env.ref('base.group_user') | cls.env.ref('mass_mailing.group_mass_mailing_user')
        cls.marketer, cls.editor = cls.env['res.users'].create([
            {'name': login, 'login': login, 'email': '%s@example.com' % login, 'group_ids': [Command.set(ids)]}
            for login, ids in (('one_marketer', groups.ids),
                               ('one_editor', (groups | cls.env.ref('base.group_partner_manager')).ids))])

    @classmethod
    def _contact_of(cls, partner):
        return cls.env['mailing.contact'].search([('partner_id', '=', partner.id)])

    # ------------------------------------------------------------------ one form
    def test_a_row_opens_the_contacts_form_with_its_arrows(self):
        MC = self.env['mailing.contact'].with_user(self.marketer)
        ids = (self.contact_bob | self.contact).ids
        res = MC.nc_open_contact(self.contact.id, ids)
        self.assertEqual((res['action']['res_model'], res['action']['res_id']), ('res.partner', self.ann.id))
        self.assertEqual(res['action']['views'], [(self.env.ref('base.view_partner_form').id, 'form')])
        self.assertEqual(res['res_ids'], [self.bob.id, self.ann.id])
        self.assertEqual(self.contact.get_formview_action()['res_model'], 'res.partner')
        self.assertIn('/res.partner/%d' % self.ann.id, self.contact.action_nc_open_last_activity()['url'])
        nobody = self.env['mailing.contact'].create({'name': 'No address'})
        self.assertFalse(MC.nc_open_contact(nobody.id, ids)['action'], 'its own form')
        plain = self.env['res.users'].create({'name': 'One other', 'login': 'one_other', 'email': 'oo@example.com',
                                              'group_ids': [Command.set(self.env.ref('base.group_user').ids)]})
        with self.assertRaises(AccessError):
            self.env['mailing.contact'].with_user(plain).nc_open_contact(self.contact.id, ids)

    def test_list_and_cards_use_it(self):
        MC = self.env['mailing.contact']
        for view, kind in (('mailing_contact_view_tree', 'list'), ('mailing_contact_view_kanban', 'kanban')):
            arch = MC.get_view(self.env.ref('mass_mailing.' + view).id, kind)['arch']
            self.assertIn('js_class="nc_mailing_contact_%s"' % kind, arch)
            self.assertIn('create="0"', arch)
            self.assertIn('action_nc_new_full_contact', arch)

    # ------------------------------------------------------------------ one history
    def _history(self, user, thread, **kw):
        return self.env['mail.message'].with_user(user)._message_fetch(None, thread=thread.with_user(user), **kw)

    def test_the_contact_shows_the_whole_history(self):
        posted = [(self.contact if i % 2 else self.ann).message_post(body='Step %d' % i, message_type='comment')
                  for i in range(8)]
        ids = [m.id for m in posted]
        whole = [i for i in self._history(self.marketer, self.ann)['messages'].ids if i in ids]
        self.assertEqual(whole, ids[::-1])
        page = self._history(self.marketer, self.ann, limit=3)['messages'].ids
        self.assertEqual(page, ids[:-4:-1])
        self.assertEqual(self._history(self.marketer, self.ann, before=page[-1], limit=3)['messages'].ids,
                         ids[4:1:-1])
        self.assertEqual(self._history(self.marketer, self.ann, after=ids[1], limit=3)['messages'].ids, ids[4:1:-1])
        self.assertEqual(self._history(self.marketer, self.ann, around=ids[4], limit=4)['messages'].ids,
                         [ids[6], ids[5], ids[4], ids[3]])
        found = self._history(self.marketer, self.ann, search_term='Step')
        self.assertEqual((found['count'], len(found['messages'])), (8, 8))
        # another contact's history, and that of the mailing contact itself, are untouched
        self.assertFalse(set(ids) & set(self._history(self.marketer, self.bob)['messages'].ids))
        # a user without Email Marketing sees the Contact's own messages only
        plain = self.env['res.users'].create({'name': 'One plain', 'login': 'one_plain', 'email': 'op@example.com',
                                              'group_ids': [Command.set(self.env.ref('base.group_user').ids)]})
        self.assertEqual([i for i in self._history(plain, self.ann)['messages'].ids if i in ids], ids[-2::-2])

    def test_last_activity_reads_both(self):
        self.contact.message_post(body='On the mailing contact', message_type='comment')
        with self.mock_mail_gateway():
            sent = self.ann.message_post(body='From Contacts', subject='Hello', message_type='comment',
                                         subtype_xmlid='mail.mt_comment', partner_ids=self.ann.ids)
        self.assertEqual((self.contact.nc_last_message_id, self.contact.nc_last_activity_type), (sent, 'email_out'))
        self.assertNotEqual(self.contact_bob.nc_last_message_id, sent)
        sent.unlink()
        self.assertIn('On the mailing contact', self.contact.nc_last_activity_summary)

    # ------------------------------------------------------------------ one set of details
    def test_an_edit_in_the_contact_reaches_the_mailing_list(self):
        tag, country = self.env['res.partner.category'].create({'name': 'One tag'}), self.env.ref('base.ae')
        self.ann.write({'name': 'Ann New', 'email': 'ann.new@example.com', 'country_id': country.id,
                        'category_id': [Command.set(tag.ids)], 'company_name': 'Ann Co'})
        c = self.contact
        self.assertEqual((c.name, c.email, c.country_id, c.tag_ids, c.company_name),
                         ('Ann New', 'ann.new@example.com', country, tag, 'Ann Co'))
        self.assertEqual(c.list_ids, self.mlist)
        self.assertEqual(self.contact_bob.name, 'One bob')

    def test_an_edit_in_the_mailing_list_reaches_the_contact(self):
        self.contact.with_user(self.editor).write({'name': 'Ann List', 'email': 'ann.list@example.com'})
        self.assertEqual((self.ann.name, self.ann.email), ('Ann List', 'ann.list@example.com'))
        # without the right to edit Contacts only the mailing contact changes
        self.contact.with_user(self.marketer).name = 'Ann Marketer'
        self.assertEqual(self.ann.name, 'Ann List')
        # the address of a person who signs in here is never changed from Email Marketing
        login = self.env['res.users'].create({'name': 'One login', 'login': 'one_login', 'email': 'ol@example.com'})
        login.partner_id.nc_mailing_list_ids = self.mlist
        self._contact_of(login.partner_id).with_user(self.editor).email = 'stolen@example.com'
        self.assertEqual(login.email, 'ol@example.com')

    def test_consent_is_never_widened(self):
        gone = self.env['mailing.contact'].create({
            'name': 'Gone', 'email': 'gone.one@example.com',
            'subscription_ids': [Command.create({'list_id': self.mlist.id, 'opt_out': True})]})
        self.bob.nc_mailing_list_ids |= self.other_list
        self.bob.email = gone.email
        state = {s.list_id: s.opt_out for s in self.contact_bob.subscription_ids}
        self.assertEqual(state, {self.mlist: True, self.other_list: False})
        self.contact.sudo().nc_marketing_refused = True
        self.ann.email = 'ann.other@example.com'
        self.assertEqual(self.contact.email, 'ann.one@example.com', 'a refusal keeps its address')

    def test_several_mailing_contacts_keep_what_differs(self):
        second = self.env['mailing.contact'].create({'name': 'One ann', 'email': 'ann.second@example.com',
                                                     'partner_id': self.ann.id})
        self.ann.write({'name': 'Ann Both', 'email': 'ann.first@example.com'})
        self.assertEqual((self.contact.name, self.contact.email), ('Ann Both', 'ann.first@example.com'))
        self.assertEqual((second.name, second.email), ('Ann Both', 'ann.second@example.com'))
