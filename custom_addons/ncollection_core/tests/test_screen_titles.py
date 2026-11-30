# -*- coding: utf-8 -*-
"""Requirement 06 (standing rule): no record of an installed model is ever titled "<model>,<id>".

The guard walks EVERY installed model that has no name field and at least one record (new models included, so a
future screen is covered without anyone remembering to add it here), and checks the saved record's title.
"""
import re

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestScreenTitles(TransactionCase):

    def test_no_record_is_titled_by_its_technical_identifier(self):
        offenders = []
        for name in sorted(self.env.registry):
            Model = self.env[name].sudo().with_context(active_test=False)
            if Model._abstract or not Model._auto or Model._rec_name:
                continue
            record = Model.search([], limit=1)
            if record and re.fullmatch(re.escape(name) + r',\d+', record.display_name or ''):
                offenders.append(name)
        self.assertFalse(offenders, "records titled by their technical identifier: %s" % offenders)

    def test_financial_appearance_title_is_human_and_translated(self):
        if 'ncollection.fin.appearance' not in self.env:
            self.skipTest('ncollection_account_core not installed')
        record = self.env['ncollection.fin.appearance'].sudo().search([], limit=1) or \
            self.env['ncollection.fin.appearance'].sudo().create({})
        self.assertEqual(record.display_name, 'Financial Appearance')

    def test_a_named_model_keeps_its_own_name(self):
        partner = self.env['res.partner'].create({'name': 'Titled Partner'})
        self.assertEqual(partner.display_name, 'Titled Partner')
