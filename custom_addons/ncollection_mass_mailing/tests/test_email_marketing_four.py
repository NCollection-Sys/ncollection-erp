# -*- coding: utf-8 -*-
"""Email Marketing R02 / R03 / R04 (after e3c808bb): the two-button toolbar, an existing mailing contact opening the
complete Contacts form (never linked on e-mail alone), and the dashboard feed of at most five rows."""
from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_directive_five_mail')
class TestEmailMarketingFour(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.MC = cls.env['mailing.contact']
        cls.mlist = cls.env['mailing.list'].create({'name': 'Four list'})
        cls.marketer = cls.env['res.users'].create({
            'name': 'Four Marketer', 'login': 'four_marketer', 'email': 'fm@example.com',
            'group_ids': [Command.set([cls.env.ref('base.group_user').id,
                                       cls.env.ref('mass_mailing.group_mass_mailing_user').id])]})

    # ------------------------------------------------------------------ R02
    def test_r02_new_and_import_use_contacts_and_keep_odoo_for_restricted_users(self):
        ctx = {'default_list_ids': [self.mlist.id]}
        new = self.MC.with_context(**ctx).action_nc_new_full_contact()
        self.assertEqual(new['res_model'], 'res.partner')
        self.assertEqual(new['context'], {'default_nc_mailing_list_ids': [self.mlist.id]})
        imp = self.MC.with_context(**ctx).action_nc_import_full_contacts()
        self.assertEqual(imp['params']['model'], 'res.partner')
        # a marketing user who may not create Contacts keeps Odoo's own New / Import of mailing contacts
        self.assertFalse(self.env['res.partner'].with_user(self.marketer).has_access('create'))
        new = self.MC.with_user(self.marketer).with_context(**ctx).action_nc_new_full_contact()
        self.assertEqual(new['res_model'], 'mailing.contact')
        imp = self.MC.with_user(self.marketer).with_context(**ctx).action_nc_import_full_contacts()
        self.assertEqual(imp['params']['model'], 'mailing.contact')

    def test_r02_list_view_has_exactly_new_and_import(self):
        arch = self.MC.get_view(self.env.ref('mass_mailing.mailing_contact_view_tree').id, 'list')['arch']
        self.assertIn('create="0"', arch)
        self.assertIn('nc_mailing_contact_list', arch)
        # the toolbar: buttons shown without a selection (Odoo's own "Add to List" appears only on selected rows)
        self.assertEqual(arch.count('display="always"'), 2, arch)
        self.assertIn('action_nc_new_full_contact', arch)
        self.assertIn('action_nc_import_full_contacts', arch)
        self.assertNotIn('name="action_import"', arch)

    # ------------------------------------------------------------------ R03
    def test_r03_linked_contact_opens_its_contact(self):
        partner = self.env['res.partner'].create({'name': 'Four Linked', 'email': 'four-linked@example.com'})
        contact = self.MC.create({'name': 'Four Linked', 'email': 'four-linked@example.com', 'partner_id': partner.id})
        action = contact.action_nc_open_contact()
        self.assertEqual((action['res_model'], action['res_id']), ('res.partner', partner.id))
        self.assertEqual(partner.nc_mailing_contact_count, 1)
        back = partner.action_nc_open_mailing_contacts()
        self.assertEqual((back['res_model'], back['res_id']), ('mailing.contact', contact.id))

    def test_r03_never_linked_on_email_alone(self):
        self.env['res.partner'].create([{'name': 'Twin %s' % i, 'email': 'four-twin@example.com'} for i in range(2)])
        one = self.env['res.partner'].create({'name': 'Single', 'email': 'four-one@example.com'})
        for address, n, opened in (('four-twin@example.com', 2, 'mailing.contact'),
                                   ('four-one@example.com', 1, 'res.partner')):
            contact = self.MC.create({'name': 'Legacy', 'email': address})
            self.assertFalse(contact.partner_id)
            self.assertEqual(len(contact.nc_partner_candidate_ids), n)
            self.assertEqual(contact.action_nc_open_contact()['res_model'], opened)
            self.assertFalse(contact.partner_id, 'shown, not linked')
        # the user's explicit choice links it, and from then on it opens the Contact
        contact.partner_id = one
        self.assertEqual(contact.action_nc_open_contact()['res_id'], one.id)

    def test_r03_unlinked_unique_opens_prefilled_contact_and_links_that_row(self):
        contact = self.MC.create({'name': 'Legacy Only', 'email': 'four-legacy@example.com',
                                  'company_name': 'Legacy Co',
                                  'list_ids': [Command.set(self.mlist.ids)]})
        contact.subscription_ids.write({'opt_out': True})
        action = contact.action_nc_open_contact()
        self.assertEqual(action['res_model'], 'res.partner')
        self.assertFalse(action.get('res_id'))
        ctx = action['context']
        self.assertEqual(ctx['default_email'], 'four-legacy@example.com')
        self.assertEqual(ctx['nc_link_mailing_contact_id'], contact.id)
        partner = self.env['res.partner'].with_context(**ctx).create(
            {'name': ctx['default_name'], 'email': ctx['default_email']})
        self.assertEqual(contact.partner_id, partner)
        self.assertEqual(self.MC.search_count([('email_normalized', '=', 'four-legacy@example.com')]), 1)
        self.assertEqual(contact.subscription_ids.mapped('opt_out'), [True])      # consent untouched

    def test_r03_no_email_stays_on_mailing_contact(self):
        contact = self.MC.create({'name': 'No Email'})
        self.assertEqual(contact.action_nc_open_contact()['res_model'], 'mailing.contact')
