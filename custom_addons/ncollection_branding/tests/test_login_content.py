# -*- coding: utf-8 -*-
"""N04: System Branding > Login Page Content (EN / AR, points ordered and shown / hidden, escaped, platform only)."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestLoginContent(HttpCase):

    def setUp(self):
        super().setUp()
        self.env['res.lang']._activate_lang('ar_001')
        self.Brand = self.env['ncollection.product.branding']
        self.brand = self.Brand.sudo()._nc_record()
        self.brand.sudo().write({'login_point_ids': [(5, 0, 0)], 'login_headline_en': False,
                                 'login_headline_ar': False, 'login_description_en': False,
                                 'login_description_ar': False})

    def _page(self, lang='en_US'):
        return self.url_open('/web/login').text

    def test_nothing_configured_keeps_the_standard_text(self):
        page = self._page()
        self.assertIn('The unified business platform for GCC companies.', page)
        self.assertIn('Role-based access for every team', page)

    def test_configured_content_in_english_and_arabic_order_and_hidden_points(self):
        self.brand.sudo().write({
            'login_headline_en': 'Run Fresh Origin anywhere', 'login_headline_ar': 'أدر أعمالك من أي مكان',
            'login_description_en': 'One line.\nSecond line.',
            'login_point_ids': [(0, 0, {'sequence': 2, 'text_en': 'Point-Beta', 'text_ar': 'الثانية'}),
                                (0, 0, {'sequence': 1, 'text_en': 'Point-Alpha', 'text_ar': 'الأولى'}),
                                (0, 0, {'sequence': 3, 'text_en': 'Hidden one', 'visible': False})]})
        page = self._page()
        self.assertIn('Run Fresh Origin anywhere', page)
        self.assertNotIn('The unified business platform', page)
        self.assertNotIn('Hidden one', page)
        self.assertNotIn('Role-based access for every team', page)
        self.assertLess(page.index('Point-Alpha'), page.index('Point-Beta'))
        content = self.Brand._nc_login_content('ar_001')
        self.assertEqual(content['headline'], 'أدر أعمالك من أي مكان')
        self.assertEqual(content['points'], ['الأولى', 'الثانية'])
        self.assertEqual(content['description'], 'One line.\nSecond line.', 'Arabic empty: the English text')

    def test_tagline_and_the_icon_of_each_point(self):
        self.assertNotIn('o_nc_login__tagline', self._page(), 'nothing configured, nothing shown')
        self.brand.sudo().write({
            'login_tagline_en': 'Cloud ERP', 'login_tagline_ar': 'نظام سحابي',
            'login_point_ids': [(0, 0, {'text_en': 'With icon', 'icon': 'accounting'}),
                                (0, 0, {'text_en': 'Without icon'})]})
        page = self._page()
        self.assertIn('Cloud ERP', page)
        self.assertIn('/img/login/accounting.webp', page.split('With icon')[0].rsplit('<li', 1)[1])
        content = self.Brand._nc_login_content('ar_001')
        self.assertEqual(content['tagline'], 'نظام سحابي')
        self.assertEqual([f['icon'] for f in content['features']], ['accounting', 'website'])
        with self.assertRaises(ValidationError):
            self.brand.sudo().write({'login_tagline_en': 'x' * 41})

    def test_every_icon_offered_exists(self):
        from odoo.tools import file_open
        for key, _label in self.env['ncollection.login.point']._fields['icon'].selection:
            with file_open('ncollection_branding/static/src/img/login/%s.webp' % key, 'rb') as handle:
                self.assertEqual(handle.read(4), b'RIFF', key)

    def test_the_later_fields_travel_both_ways_and_an_older_platform_never_clears_them(self):
        self.brand.sudo().write({'login_tagline_en': 'Cloud ERP',
                                 'login_point_ids': [(0, 0, {'text_en': 'One', 'icon': 'lock'})]})
        older = self.Brand._nc_login_payload()
        self.assertNotIn('login_tagline_en', older)
        self.assertEqual(older['points'], [['One', False, True]])
        payload = self.Brand._nc_login_payload(details=True)
        self.assertEqual(payload['points'], [['One', False, True, 'lock']])
        self.assertEqual(self.Brand._nc_apply_login_content(payload), [], 'the same content changes nothing')
        self.Brand._nc_apply_login_content(older)
        self.assertEqual(self.brand.login_tagline_en, 'Cloud ERP')
        with self.assertRaises(ValidationError):
            self.Brand._nc_apply_login_content({'points': [['A', False, True, '../../secret']]})

    def test_markup_is_shown_as_text_never_run(self):
        self.brand.sudo().write({'login_headline_en': '<script>alert(1)</script><b>x</b>'})
        page = self._page()
        self.assertNotIn('<script>alert(1)</script>', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)

    def test_validation_limits(self):
        with self.assertRaises(ValidationError):
            self.brand.sudo().write({'login_headline_en': 'x' * 121})
        with self.assertRaises(ValidationError):
            self.brand.sudo().write({'login_headline_en': 'bad\x07bell'})
        with self.assertRaises(ValidationError):
            self.brand.sudo().write({'login_point_ids': [(0, 0, {'text_en': 'p%s' % i}) for i in range(9)]})

    def test_only_platform_staff_edit_it(self):
        # The TENANT Owner (Option A: no group_system). base.group_system is not used: in a database that also
        # carries ncollection_subscription it implies Platform Admin, i.e. platform staff, who MAY edit.
        owner_group = self.env.ref('ncollection_core.group_role_owner', raise_if_not_found=False) \
            or self.env.ref('base.group_erp_manager')
        owner = self.env['res.users'].create({'name': 'N04 owner', 'login': 'n04owner',
                                              'group_ids': [(6, 0, [owner_group.id])]})
        with self.assertRaises(AccessError):
            self.brand.with_user(owner).write({'login_headline_en': 'Hijack'})
        with self.assertRaises(AccessError):
            self.env['ncollection.login.point'].with_user(owner).sudo().create(
                {'brand_id': self.brand.id, 'text_en': 'Hijack'})

    def test_tenant_applies_the_platform_payload_and_refuses_a_bad_one(self):
        payload = {'login_headline_en': 'From the platform', 'login_headline_ar': False,
                   'login_description_en': False, 'login_description_ar': False,
                   'points': [['A', 'أ', True], ['B', False, False]]}
        self.assertTrue(self.Brand._nc_apply_login_content(payload))
        self.assertEqual(self.Brand._nc_login_content('en_US')['points'], ['A'])
        self.assertEqual(self.Brand._nc_apply_login_content(payload), [], 'idempotent')
        with self.assertRaises(ValidationError):
            self.Brand._nc_apply_login_content({'login_headline_en': 'x', 'evil_field': 1})
        with self.assertRaises(ValidationError):
            self.Brand._nc_apply_login_content({'points': [['A', 'B']]})
