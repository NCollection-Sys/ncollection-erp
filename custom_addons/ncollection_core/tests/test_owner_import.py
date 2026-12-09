# -*- coding: utf-8 -*-
"""N06: the tenant Owner (Option A: no group_erp_manager) can open the import screen of contacts."""
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestOwnerImport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # a contact Properties definition, as every workspace that ever added a property has (Atlas Fresh: 2)
        field = cls.env['ir.model.fields']._get('res.partner', 'properties')
        Definition = cls.env['properties.base.definition'].sudo()
        definition = Definition.search([('properties_field_id', '=', field.id)]) or Definition.create(
            {'properties_field_id': field.id})
        cls.definition = definition
        definition.properties_definition = [{'name': 'n06_tag', 'type': 'char', 'string': 'N06 tag'}]

    def test_the_owner_lists_the_import_fields_of_contacts(self):
        # the real Owner reaches Properties definitions through Email Marketing (mass_mailing's read right on them)
        groups = 'base.group_user,ncollection_core.group_role_owner'
        if self.env.ref('mass_mailing.group_mass_mailing_user', raise_if_not_found=False):
            groups += ',mass_mailing.group_mass_mailing_user'
        owner = new_test_user(self.env, login='n06owner', groups=groups)
        self.assertFalse(owner.has_group('base.group_erp_manager'), 'the Owner is least-privilege (Option A)')
        Import = self.env['base_import.import'].with_user(owner)
        fields_tree = Import.create({'res_model': 'res.partner'}).get_fields_tree('res.partner')
        ids = [f['id'] for f in fields_tree]
        self.assertIn('name', ids)
        # the exact line core's import screen dies on: the definition's label, read as the Owner
        self.assertEqual(self.definition.with_user(owner).display_name, 'Contact Properties')

    def test_no_read_right_on_fields_is_granted(self):
        owner = new_test_user(self.env, login='n06owner2', groups='base.group_user,ncollection_core.group_role_owner')
        with self.assertRaises(AccessError):
            self.env['ir.model.fields'].with_user(owner).search([], limit=1).read(['name'])
