# -*- coding: utf-8 -*-
"""Directive five, R10 / R11: one canonical contact; Mailing Lists on the form and as an import column (| separated,
additive, validated, never re-subscribing); 500-row imports from Contacts and from Email Marketing."""
import csv
import io

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_directive_five_mail')
class TestContactMailingLists(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        List = cls.env['mailing.list']
        cls.uae = List.create({'name': 'UAE Buyers'})
        cls.eu = List.create({'name': 'European Buyers'})
        cls.Partner = cls.env['res.partner']

    def _import(self, rows, context=None):
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(['Name', 'Email', 'Company Name', 'Mailing Lists', 'Website'])
        writer.writerows(rows)
        Import = self.env['base_import.import'].with_context(**(context or {}))
        wizard = Import.create({'res_model': 'res.partner', 'file': buf.getvalue().encode(),
                                'file_type': 'text/csv', 'file_name': 'contacts.csv'})
        return wizard.execute_import(
            ['name', 'email', 'company_name', 'nc_mailing_lists_import', 'website'],
            ['Name', 'Email', 'Company Name', 'Mailing Lists', 'Website'],
            {'quoting': '"', 'separator': ',', 'has_headers': True})

    def _members(self, mlist):
        return self.env['mailing.subscription'].search([('list_id', '=', mlist.id), ('opt_out', '=', False)])

    def test_01_import_500_from_contacts_with_one_or_two_lists(self):
        rows = [['Co %03d' % i, 'c%03d@example.com' % i, 'Co %03d' % i,
                 'UAE Buyers | European Buyers' if i % 2 else 'UAE Buyers', 'https://c%03d.example.com' % i]
                for i in range(500)]
        result = self._import(rows)
        self.assertFalse([m for m in result['messages'] if m['type'] == 'error'], result['messages'][:3])
        self.assertEqual(len(result['ids']), 500)
        self.assertEqual(len(self._members(self.uae)), 500)
        self.assertEqual(len(self._members(self.eu)), 250)
        partners = self.Partner.browse(result['ids'])
        self.assertEqual(len(self.env['mailing.contact'].search([('partner_id', 'in', partners.ids)])), 500,
                         "exactly one mailing contact per contact")
        self.assertEqual(partners[1].website, 'https://c001.example.com')
        # re-import the same file: no duplicate membership, no duplicate mailing contact
        self._import([[r[0], r[1], r[2], r[3], r[4]] for r in rows[:20]])
        self.assertEqual(len(self._members(self.uae)), 500)

    def test_02_import_500_from_email_marketing_preselects_the_list(self):
        rows = [['Em %03d' % i, 'e%03d@example.com' % i, '', '', ''] for i in range(500)]
        result = self._import(rows, {'nc_default_mailing_list_id': self.eu.id})
        self.assertEqual(len(result['ids']), 500)
        self.assertEqual(len(self._members(self.eu)), 500)

    def test_03_unknown_or_ambiguous_list_reports_the_row(self):
        self.env['mailing.list'].create({'name': 'Twins'})
        self.env['mailing.list'].create({'name': 'Twins'})
        for value in ('No Such List', 'Twins'):
            result = self._import([['X', 'x@example.com', '', value, '']])
            errors = [m for m in result['messages'] if m['type'] == 'error']
            self.assertTrue(errors, value)
            self.assertFalse(self.env['mailing.list'].search_count([('name', '=', 'No Such List')]))

    def test_04_blank_cell_keeps_memberships(self):
        partner = self.Partner.create({'name': 'Keep', 'email': 'keep@example.com',
                                       'nc_mailing_list_ids': [(6, 0, (self.uae | self.eu).ids)]})
        partner.write({'nc_mailing_lists_import': False})
        partner.write({'nc_mailing_lists_import': 'UAE Buyers'})
        partner.invalidate_recordset()
        self.assertEqual(partner.nc_mailing_list_ids, self.uae | self.eu)

    def test_05_opted_out_is_never_resubscribed(self):
        partner = self.Partner.create({'name': 'Out', 'email': 'out@example.com',
                                       'nc_mailing_list_ids': [(6, 0, self.uae.ids)]})
        sub = self.env['mailing.subscription'].search([('list_id', '=', self.uae.id),
                                                       ('contact_id.partner_id', '=', partner.id)])
        sub.opt_out = True
        with self.assertRaises(UserError):
            partner.write({'nc_mailing_lists_import': 'UAE Buyers'})
        self.assertTrue(sub.opt_out)

    def test_06_form_with_several_lists_and_removal(self):
        form = Form(self.Partner)
        form.name = 'Form Person'
        form.email = 'form@example.com'
        form.nc_mailing_list_ids.add(self.uae)
        form.nc_mailing_list_ids.add(self.eu)
        partner = form.save()
        self.assertEqual(partner.nc_mailing_list_ids, self.uae | self.eu)
        partner.write({'nc_mailing_list_ids': [(3, self.eu.id)]})
        partner.invalidate_recordset()
        self.assertEqual(partner.nc_mailing_list_ids, self.uae)
        # created from inside a list: the list is pre-selected
        # exactly as the list header button calls it: on the (empty) selection, through call_kw
        from odoo.service.model import call_kw
        # the web client sends the action's context as the 'context' kwarg (call_kw REPLACES the env context with it)
        action = call_kw(self.env['mailing.contact'], 'action_nc_new_full_contact', [[]],
                         {'context': {'default_list_ids': [self.eu.id]}})
        self.assertEqual(call_kw(self.env['mailing.contact'], 'action_nc_import_full_contacts', [[]], {})['tag'],
                         'import')
        self.assertEqual(action['res_model'], 'res.partner')
        self.assertEqual(action['context']['default_nc_mailing_list_ids'], [self.eu.id])
        # the form opened by that action: list pre-selected, a second list the user adds is kept
        form = Form(self.Partner.with_context(**action['context']))
        form.name = 'From the list'
        form.email = 'fromlist@example.com'
        form.nc_mailing_list_ids.add(self.uae)
        made = form.save()
        self.assertEqual(made.nc_mailing_list_ids, self.uae | self.eu)
        # opened from a mailing list record (active_model / active_id) works the same
        action = call_kw(self.env['mailing.contact'], 'action_nc_new_full_contact', [[]],
                         {'context': {'active_model': 'mailing.list', 'active_id': self.uae.id}})
        self.assertEqual(action['context']['default_nc_mailing_list_ids'], [self.uae.id])

    def test_07_import_screen_offers_every_contact_field(self):
        fields_tree = self.env['base_import.import'].get_fields_tree('res.partner')
        names = {f['name'] for f in fields_tree}
        for name in ('nc_mailing_lists_import', 'user_id', 'website', 'category_id', 'country_id'):
            self.assertIn(name, names)

    def test_08_import_never_rewrites_a_user_or_company_identity(self):
        user = self.env['res.users'].create({'name': 'Real Person', 'login': 'd5_real', 'email': 'real@example.com',
                                             'group_ids': [(6, 0, [self.env.ref('base.group_user').id])]})
        self._import([['Renamed By File', 'real@example.com', '', '', '']])
        self.assertEqual(user.partner_id.name, 'Real Person')
        company_mail = 'company-d5@example.com'
        self.env.company.partner_id.email = company_mail
        name = self.env.company.partner_id.name
        self._import([['Renamed Company', company_mail, '', '', '']])
        self.assertEqual(self.env.company.partner_id.name, name)

    def test_09_no_mailing_right_no_error(self):
        plain = self.env['res.users'].create({'name': 'Plain', 'login': 'd5_plain', 'group_ids': [
            (6, 0, [self.env.ref('base.group_user').id, self.env.ref('base.group_partner_manager').id])]})
        made = self.Partner.with_user(plain).create({'name': 'Made by plain', 'email': 'plain@example.com'})
        self.assertFalse(made.sudo().nc_mailing_list_ids)
        self.assertNotIn('nc_mailing_list_ids', self.Partner.with_user(plain).fields_get())
        with self.assertRaises(AccessError):              # membership changes still need Email Marketing rights
            self.Partner.with_user(plain).create({'name': 'Sneaky', 'email': 'sneaky@example.com',
                                                  'nc_mailing_list_ids': [(6, 0, self.uae.ids)]})

    def test_10_blank_cells_keep_stored_values(self):
        partner = self.Partner.create({'name': 'Keep Me', 'email': 'keepme@example.com',
                                       'website': 'https://keep.example',
                                       'company_name': 'Keep Co'})
        result = self._import([['Keep Me', 'keepme@example.com', '', '', '']])
        self.assertEqual(result['ids'], [partner.id])
        self.assertEqual((partner.website, partner.company_name), ('https://keep.example', 'Keep Co'))
        self._import([['Keep Me', 'keepme@example.com', 'New Co', '', '']])
        self.assertEqual(partner.company_name, 'New Co', 'a filled cell still updates')

    def test_11_same_new_email_twice_in_one_file_is_one_contact(self):
        result = self._import([['Twin', 'twin@example.com', '', 'UAE Buyers', ''],
                               ['Twin Later', 'TWIN@example.com', '', 'European Buyers', 'https://twin.example']])
        self.assertFalse([m for m in result['messages'] if m['type'] == 'error'])
        twins = self.Partner.search([('email_normalized', '=', 'twin@example.com')])
        self.assertEqual(len(twins), 1)
        self.assertEqual(twins.name, 'Twin Later', 'later rows win, in file order')
        self.assertEqual(twins.website, 'https://twin.example')
        self.assertEqual(twins.nc_mailing_list_ids, self.uae | self.eu)
        self.assertEqual(len(self.env['mailing.contact'].search([('partner_id', '=', twins.id)])), 1)

    def test_12_matching_is_one_query_for_the_batch(self):
        for i in range(50):
            self.Partner.create({'name': 'Q%d' % i, 'email': 'q%d@example.com' % i})
        from unittest.mock import patch
        Partner = self.Partner.with_context(import_file=True)
        Model = type(self.Partner)
        original = Model.search
        searched = []

        def counting(model, domain, *a, **kw):
            if model._name == 'res.partner' and any(isinstance(t, (list, tuple)) and t[0] == 'email_normalized'
                                                    for t in domain):
                searched.append(domain)
            return original(model, domain, *a, **kw)
        with patch.object(Model, 'search', counting):
            Partner.create([{'name': 'Q%d new' % i, 'email': 'q%d@example.com' % i} for i in range(50)])
        self.assertEqual(len(searched), 1, 'one e-mail search for the whole batch, not one per row')
        self.assertEqual(self.Partner.search_count([('email', '=like', 'q%@example.com')]), 50)
