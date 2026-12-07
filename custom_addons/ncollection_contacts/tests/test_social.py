# -*- coding: utf-8 -*-
"""Social profiles on contacts: normalisation, safety, search, and the Excel template (new and old) through Odoo's
own import."""


from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open

from ..models.res_partner import SOCIAL, normalize_social


@tagged('post_install', '-at_install')
class TestSocial(TransactionCase):

    def test_links_and_handles_are_kept_and_linked_safely(self):
        partner = self.env['res.partner'].create({
            'name': 'Social Co', 'is_company': True,
            'nc_linkedin': ' https://www.linkedin.com/company/social-co ', 'nc_facebook': 'facebook.com/socialco',
            'nc_instagram': '@social.co', 'nc_x': 'socialco'})
        self.assertEqual(partner.nc_linkedin, 'https://www.linkedin.com/company/social-co')
        self.assertEqual(partner.nc_facebook, 'https://facebook.com/socialco')
        self.assertEqual(partner.nc_instagram, 'social.co')
        self.assertEqual(partner.nc_instagram_url, 'https://www.instagram.com/social.co')
        self.assertEqual(partner.nc_x_url, 'https://x.com/socialco')
        person = self.env['res.partner'].create({'name': 'Social Person', 'parent_id': partner.id, 'nc_x': '@person'})
        self.assertEqual(person.nc_x, 'person')
        self.assertTrue(person.nc_has_social)
        self.assertIn(partner, self.env['res.partner'].search([('nc_has_social', '=', True)]))

    def test_unsafe_values_are_refused(self):
        for bad in ('javascript:alert(1)', 'data:text/html,x', 'ftp://x.com/a', '=HYPERLINK("x")', '+cmd', '-1+2',
                    'has space', '<b>x</b>', 'https://x.com/"><script>', 'two\nlines', 'https://x.com/a\nb'):
            with self.assertRaises(ValidationError, msg=bad):
                self.env['res.partner'].create({'name': 'Bad', 'nc_linkedin': bad})
        with self.assertRaises(ValueError):
            normalize_social('javascript://x')

    def test_empty_values_and_other_fields_are_untouched(self):
        partner = self.env['res.partner'].create({'name': 'Plain', 'website': 'https://plain.test', 'ref': 'R1'})
        partner.write({'nc_linkedin': ''})
        self.assertFalse(partner.nc_linkedin)
        self.assertEqual((partner.website, partner.ref), ('https://plain.test', 'R1'))
        partner.write({'phone': '+971 50 000 0000'})          # a write without social fields changes none of them
        self.assertFalse(any(partner[f] for f in SOCIAL))

    def _import(self, path):
        with file_open(path, 'rb') as handle:
            data = handle.read()
        wizard = self.env['base_import.import'].create({
            'res_model': 'res.partner', 'file': data, 'file_name': 'contacts.xlsx',
            'file_type': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
        preview = wizard.parse_preview({'has_headers': True, 'quoting': '"', 'separator': ','})
        self.assertFalse(preview.get('error'), preview.get('error'))
        headers = preview['headers']
        mapping = [(preview['matches'].get(i) or [False])[0] if preview['matches'].get(i) else False
                   for i in range(len(headers))]
        result = wizard.execute_import(mapping, headers, {'has_headers': True, 'quoting': '"', 'separator': ',',
                                                          'name_create_enabled_fields': {'category_id': True}})
        self.assertFalse([m for m in result.get('messages', []) if m.get('type') == 'error'], result.get('messages'))
        return headers, mapping

    def test_the_new_template_imports_the_four_columns_after_website(self):
        template = self.env['res.partner'].get_import_templates()[0]['template']
        self.assertIn('ncollection_contacts', template)
        headers, mapping = self._import('ncollection_contacts/static/xls/contacts_import_template.xlsx')
        self.assertEqual(headers[4:6], ['Phone', 'WhatsApp'])          # R06: WhatsApp right after Phone
        self.assertEqual(mapping[5], 'nc_whatsapp')
        self.assertEqual(headers[13:22], ['Website', 'LinkedIn', 'Facebook', 'Instagram', 'X (Twitter)', 'Tags',
                                          'Contact Owner', 'Reference', 'Notes'])
        self.assertEqual(mapping[19], 'nc_contact_owner_id')            # R07: owner column maps by its label
        self.assertEqual(mapping[14:18], ['nc_linkedin', 'nc_facebook', 'nc_instagram', 'nc_x'])
        imported = self.env['res.partner'].search([('name', '=', 'Timberloom')], order='id desc', limit=1)
        self.assertEqual(imported.nc_instagram, 'timberloom')
        self.assertEqual(imported.nc_linkedin, 'https://www.linkedin.com/company/timberloom')
        self.assertEqual(imported.ref, 'CUST112358')                 # columns after the new ones still land right
        self.assertTrue(self.env['res.partner'].search([('nc_whatsapp', '=', '+493055501287')]))  # text, normalised

    def test_an_old_template_still_imports(self):
        headers, mapping = self._import('base/static/xls/contacts_import_template.xlsx')
        self.assertEqual(headers[12:16], ['Website', 'Tags', 'Reference', 'Notes'])
        self.assertNotIn('nc_linkedin', mapping)
        imported = self.env['res.partner'].search([('name', '=', 'Timberloom')], order='id desc', limit=1)
        self.assertEqual(imported.ref, 'CUST112358')
        self.assertFalse(imported.nc_linkedin)

    def test_export_round_trip_keeps_the_values(self):
        partner = self.env['res.partner'].create({'name': 'Round Trip', 'nc_linkedin': 'roundtrip', 'nc_x': '@rt'})
        rows = partner.export_data(['name', 'nc_linkedin', 'nc_facebook', 'nc_instagram', 'nc_x'])['datas']
        self.assertEqual(rows[0], ['Round Trip', 'roundtrip', '', '', 'rt'])
        copy = self.env['res.partner'].create({'name': 'Round Trip 2', 'nc_linkedin': rows[0][1], 'nc_x': rows[0][4]})
        self.assertEqual((copy.nc_linkedin, copy.nc_x), ('roundtrip', 'rt'))
