# -*- coding: utf-8 -*-
"""R06: Country cells resolve in any interface language (never guessed, never silently dropped), and the WhatsApp
number is its own field, kept as text (leading 0, +), through the form, the import and the export."""
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..models.country_resolver import normalize, resolve_country
from ..models.res_partner import clean_import_phone, normalize_whatsapp, whatsapp_url

OPTIONS = {'has_headers': True, 'quoting': '"', 'separator': ',', 'encoding': 'utf-8'}


@tagged('post_install', '-at_install')
class TestCountryAndWhatsApp(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('ar_001')
        cls.eg = cls.env.ref('base.eg')
        cls.ae = cls.env.ref('base.ae')
        cls.sa = cls.env.ref('base.sa')

    def _import(self, csv_text, lang):
        wizard = self.env['base_import.import'].with_context(lang=lang).create({
            'res_model': 'res.partner', 'file': csv_text.encode('utf-8'), 'file_name': 'c.csv',
            'file_type': 'text/csv'})
        headers = csv_text.splitlines()[0].split(',')
        mapping = {'Name': 'name', 'Country': 'country_id', 'Phone': 'phone', 'WhatsApp': 'nc_whatsapp'}
        return wizard.execute_import([mapping[h] for h in headers], headers, dict(OPTIONS))

    # ------------------------------------------------------------------ country resolution
    def test_every_form_of_a_country_resolves_to_that_one_country(self):
        cases = {
            self.eg: ['Egypt', 'egypt ', ' EGYPT', 'مصر', 'EG', 'eg', 'EGY', 'Arab Republic of Egypt'],
            self.ae: ['United Arab Emirates', 'UAE', 'U.A.E.', 'الإمارات', 'الامارات العربية المتحدة', 'AE', 'ARE'],
            self.sa: ['Saudi Arabia', 'KSA', 'السعودية', 'SA', 'SAU'],
        }
        for country, values in cases.items():
            for value in values:
                self.assertEqual(resolve_country(self.env, value), {country.id}, value)

    def test_unknown_values_resolve_to_nothing(self):
        for value in ('Atlantis', 'XX', 'ZZZ', '', '   ', '12'):
            self.assertEqual(resolve_country(self.env, value), set(), value)

    def test_normalisation_folds_case_spacing_punctuation_and_arabic_variants(self):
        self.assertEqual(normalize('  U.A.E.  '), 'u a e')
        self.assertEqual(normalize('الإمارات'), normalize('الامارات'))
        self.assertEqual(normalize('السعودية'), normalize('السعوديه'))

    def test_an_arabic_interface_imports_english_names_codes_and_aliases(self):
        csv = ('Name,Country\nR06 A,Egypt\nR06 B,UAE\nR06 C,sau\nR06 D, united arab emirates \nR06 E,مصر\n'
               'R06 F,EG\n')
        for lang in ('ar_001', 'en_US'):
            self.env['res.partner'].search([('name', '=like', 'R06 %')]).unlink()
            result = self._import(csv, lang)
            self.assertFalse(result.get('messages'), (lang, result.get('messages')))
            got = {p.name: p.country_id for p in self.env['res.partner'].search([('name', '=like', 'R06 %')])}
            self.assertEqual(got, {'R06 A': self.eg, 'R06 B': self.ae, 'R06 C': self.sa, 'R06 D': self.ae,
                                   'R06 E': self.eg, 'R06 F': self.eg}, lang)

    def test_an_unknown_country_refuses_the_row_with_its_value_instead_of_dropping_it(self):
        result = self._import('Name,Country\nR06 X,Atlantis\n', 'ar_001')
        errors = [m for m in result.get('messages', []) if m.get('type') == 'error']
        self.assertTrue(errors)
        self.assertIn('Atlantis', errors[0]['message'])
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'R06 X')]))

    def test_an_ambiguous_country_is_refused_never_guessed(self):
        # two countries given the same name in one language: the importer must refuse rather than pick one
        # (names are unique per language, so the clash is across languages: one country's Arabic name is another's
        # English name)
        Country = self.env['res.country']
        first = Country.create({'name': 'R06 Twinland', 'code': 'Q1'})
        second = Country.create({'name': 'R06 Otherland', 'code': 'Q2'})
        second.with_context(lang='ar_001').name = 'R06 Twinland'
        self.assertEqual(len(resolve_country(self.env, 'R06 Twinland')), 2)
        result = self._import('Name,Country\nR06 Y,R06 Twinland\n', 'en_US')
        errors = [m for m in result.get('messages', []) if m.get('type') == 'error']
        self.assertTrue(errors and 'ambiguous' in errors[0]['message'], result)
        self.assertEqual(resolve_country(self.env, 'Q1'), {first.id})      # the code still resolves exactly

    # ------------------------------------------------------------------ WhatsApp
    def test_whatsapp_numbers_are_kept_as_text(self):
        self.assertEqual(normalize_whatsapp('+971 50 123 4567'), '+971501234567')
        self.assertEqual(normalize_whatsapp('00971-50-123-4567'), '+971501234567')
        self.assertEqual(normalize_whatsapp('0501234567'), '0501234567')            # leading zero kept
        self.assertEqual(normalize_whatsapp('(010) 1234.5678'), '01012345678')
        self.assertEqual(normalize_whatsapp('201012345678.0'), '201012345678')      # spreadsheet float
        self.assertFalse(normalize_whatsapp('  '))
        for bad in ('abc', '=1+1', '+', '12', '+97150123456789012345', 'javascript:alert(1)'):
            with self.assertRaises(ValueError, msg=bad):
                normalize_whatsapp(bad)

    def test_brackets_and_invisible_marks_are_ignored(self):
        for written in ('(+1) 305 5550123', '(+1) 305 555 0123\u200f', '\u202a+1 (305) 555-0123\u202c',
                        '[+1] 305 5550123',
                        '(001) 305 5550123', '+1\u00a0305\u2011555\u20110123', '\uff08+1\uff09305 5550123',
                        '(+\u0661) \u0663\u0660\u0665 5550123'):
            self.assertEqual(normalize_whatsapp(written), '+13055550123', ascii(written))
            self.assertEqual(clean_import_phone(written), '+13055550123', ascii(written))
        self.assertEqual(normalize_whatsapp('+44 (0)20 7946 0000'), '+442079460000')
        self.assertEqual(normalize_whatsapp('+39 (0)6 1234567'), '+39061234567')
        self.assertEqual(normalize_whatsapp('(0)50 123 4567'), '0501234567')

    def test_a_phone_cell_that_is_not_one_number_is_kept(self):
        for written in ('04 111 1111 / 04 222 2222', '+971 4 111 1111 ext 12', 'reception'):
            self.assertEqual(clean_import_phone(written), written)

    def test_import_of_a_sheet_with_brackets(self):
        csv = ('Name,Phone,WhatsApp\nR06 B1,(+1) 305 5550123,(+1) 305 555 0123\u200f\n'
               'R06 B2,04 111 1111 / 04 222 2222,\n')
        for lang in ('ar_001', 'en_US'):
            self.env['res.partner'].search([('name', '=like', 'R06 B%')]).unlink()
            result = self._import(csv, lang)
            self.assertFalse(result.get('messages'), result.get('messages'))
            got = {p.name: (p.phone, p.nc_whatsapp, p.nc_whatsapp_url)
                   for p in self.env['res.partner'].search([('name', '=like', 'R06 B%')])}
            self.assertEqual(got, {
                'R06 B1': ('+13055550123', '+13055550123', 'https://wa.me/13055550123'),
                'R06 B2': ('04 111 1111 / 04 222 2222', False, False)})

    def test_typing_a_phone_in_the_form_is_left_as_typed(self):
        partner = self.env['res.partner'].create({'name': 'R06 FORM', 'phone': '(04) 111 1111'})
        self.assertEqual(partner.phone, '(04) 111 1111')

    def test_link_only_for_an_international_number(self):
        self.assertEqual(whatsapp_url('+971501234567'), 'https://wa.me/971501234567')
        self.assertFalse(whatsapp_url('0501234567'))            # no country code: never guessed into one

    def test_whatsapp_is_independent_of_phone_on_the_contact(self):
        partner = self.env['res.partner'].create({'name': 'R06 WA', 'phone': '+971 4 000 0000',
                                                  'nc_whatsapp': '+971 50 111 2222'})
        self.assertEqual((partner.phone, partner.nc_whatsapp), ('+971 4 000 0000', '+971501112222'))
        self.assertEqual(partner.nc_whatsapp_url, 'https://wa.me/971501112222')
        partner.write({'phone': '+971 4 999 9999'})
        self.assertEqual(partner.nc_whatsapp, '+971501112222')
        with self.assertRaises(ValidationError):
            partner.write({'nc_whatsapp': 'not a number'})

    def test_import_keeps_leading_zero_plus_and_blank(self):
        csv = ('Name,Phone,WhatsApp\nR06 W1,+20 2 1111 1111,01012345678\nR06 W2,,+971501234567\nR06 W3,0500,\n')
        result = self._import(csv, 'ar_001')
        self.assertFalse(result.get('messages'), result.get('messages'))
        got = {p.name: (p.phone or '', p.nc_whatsapp or '')
               for p in self.env['res.partner'].search([('name', '=like', 'R06 W%')])}
        self.assertEqual(got, {'R06 W1': ('+20211111111', '01012345678'), 'R06 W2': ('', '+971501234567'),
                               'R06 W3': ('0500', '')})

    def test_import_refuses_an_invalid_whatsapp_row(self):
        result = self._import('Name,WhatsApp\nR06 BAD,hello\n', 'en_US')
        self.assertTrue([m for m in result.get('messages', []) if m.get('type') == 'error'])
        self.assertFalse(self.env['res.partner'].search([('name', '=', 'R06 BAD')]))

    def test_export_round_trip_keeps_whatsapp(self):
        partner = self.env['res.partner'].create({'name': 'R06 EXP', 'nc_whatsapp': '0501234567'})
        rows = partner.export_data(['name', 'nc_whatsapp'])['datas']
        self.assertEqual(rows[0], ['R06 EXP', '0501234567'])
