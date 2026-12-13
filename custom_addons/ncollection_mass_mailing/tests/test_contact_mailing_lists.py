# -*- coding: utf-8 -*-
"""Directive five, R10 / R11: one canonical contact; Mailing Lists on the form and as an import column (| separated,
additive, validated, never re-subscribing); 500-row imports from Contacts and from Email Marketing."""
import csv
import io

from odoo.exceptions import UserError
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
        action = call_kw(self.env['mailing.contact'].with_context(default_list_ids=[self.eu.id]),
                         'action_nc_new_full_contact', [[]], {})
        self.assertEqual(call_kw(self.env['mailing.contact'], 'action_nc_import_full_contacts', [[]], {})['tag'],
                         'import')
        self.assertEqual(action['res_model'], 'res.partner')
        self.assertEqual(action['context']['default_nc_mailing_list_ids'], [self.eu.id])

    def test_07_import_screen_offers_every_contact_field(self):
        fields_tree = self.env['base_import.import'].get_fields_tree('res.partner')
        names = {f['name'] for f in fields_tree}
        for name in ('nc_mailing_lists_import', 'user_id', 'website', 'category_id', 'country_id'):
            self.assertIn(name, names)
