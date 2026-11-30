# -*- coding: utf-8 -*-
"""Requirement 03: the Contacts picker of Email Marketing reaches every authorised contact (not one page of 80) and
filters by Tags natively; importing through it never overrides a refusal."""
from lxml import etree

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestContactPicker(TransactionCase):

    def test_picker_search_view_has_native_tags(self):
        view = self.env.ref('ncollection_mass_mailing.view_res_partner_search_nc_pick')
        arch = etree.fromstring(self.env['res.partner'].get_views([(view.id, 'search')])['views']['search']['arch'])
        panel = arch.xpath('//searchpanel/field[@name="category_id"]')
        self.assertTrue(panel and panel[0].get('select') == 'multi', 'Tags is a multi-select search panel')
        self.assertTrue(arch.xpath('//field[@name="category_id"][not(ancestor::searchpanel)]'), 'Tags is searchable')

    def test_both_pickers_open_the_tags_search_view(self):
        for xmlid in ('ncollection_mass_mailing.view_nc_mailing_audience_form',
                      'ncollection_mass_mailing.view_nc_mailing_import_partner_form'):
            arch = self.env.ref(xmlid).arch
            self.assertIn('view_res_partner_search_nc_pick', arch, xmlid)
            self.assertIn('nc_select_search_panel', arch, xmlid)

    def test_server_side_tag_search_covers_every_page(self):
        tag = self.env['res.partner.category'].create({'name': 'R03 test tag'})
        partners = self.env['res.partner'].create([
            {'name': 'R03 P%03d' % i, 'email': 'r03t%03d@example.com' % i, 'category_id': [(6, 0, tag.ids)]}
            for i in range(130)])
        found = self.env['res.partner'].search([('category_id', 'child_of', tag.ids), ('email', '!=', False)])
        self.assertEqual(found & partners, partners, 'all 130 found, far beyond one page of 80')
