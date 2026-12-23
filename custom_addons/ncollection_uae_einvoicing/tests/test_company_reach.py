# -*- coding: utf-8 -*-
"""Settings stay with companies their manager may manage; a production confirmation that ended does not come back."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tools import file_open

from .common import EInvoiceCase

MANAGER = 'ncollection_uae_einvoicing.group_einvoice_manager'


@tagged('post_install', '-at_install')
class TestCompanyReach(EInvoiceCase):

    def test_a_manager_cannot_hand_settings_to_another_company(self):
        other = self.env['res.company'].create({'name': 'Out of reach LLC'})
        manager = self._user('reach-manager', [MANAGER, 'base.group_user'])
        Config = self.env['ncollection.einvoice.config']
        config = Config.search([('company_id', '=', self.company.id)]) or Config.create(
            {'company_id': self.company.id})
        Provider = self.env['ncollection.einvoice.provider']
        provider = Provider.search([('company_id', '=', self.company.id)]) or Provider.create(
            {'name': 'P', 'company_id': self.company.id})
        tax_map = self.env['ncollection.einvoice.tax.map'].search([('company_id', '=', self.company.id)], limit=1)
        # a tax of this company cannot be mapped for another one: the older rule answers first
        for record, refusal in ((config, AccessError), (provider, AccessError), (tax_map, ValidationError)):
            with self.assertRaises(refusal, msg=record._name), self.cr.savepoint():
                record.with_user(manager).with_context(allowed_company_ids=self.company.ids).write(
                    {'company_id': other.id})
            record.invalidate_recordset()
            self.assertEqual(record.company_id, self.company)

    def test_a_line_never_takes_its_document_from_the_context(self):
        record = self._einvoice()
        record.action_prepare()
        line = record.line_ids[:1]
        with self.assertRaises(ValidationError):
            self.env['ncollection.einvoice.line'].with_context(default_einvoice_id=record.id).create(
                {'move_line_id': line.move_line_id.id})

    def test_a_neutralized_copy_must_confirm_again(self):
        provider = self.env['ncollection.einvoice.provider'].search([('company_id', '=', self.company.id)]) or \
            self.env['ncollection.einvoice.provider'].create({'name': 'P', 'company_id': self.company.id})
        provider.sudo().write({'nc_live_key': 'confirmed', 'nc_webhook_enabled': True})
        self.env.flush_all()
        with file_open('ncollection_uae_einvoicing/data/neutralize.sql') as script:
            self.env.cr.execute(script.read())
        provider.invalidate_recordset()
        self.assertFalse(provider.sudo().nc_live_key or provider.nc_webhook_enabled)
