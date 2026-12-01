# -*- coding: utf-8 -*-
"""Requirement 08 (Field Manager) and Requirement 09 (real default lines), after 56b1422e.

R08 root causes guarded here:
  * the configuration screen was EMPTY until a hidden "Load" button was pressed - the manager is populated from the
    real form on open;
  * the layout never reached the real invoice screen: Odoo 19's web client strips ``default_*`` keys from the
    ``get_views`` context, so the document type must be read from the ``action_id`` the request carries.
R09 root cause: the default lines were decorative filler rows; now real lines flagged ``nc_placeholder`` are discarded
on save only while untouched.
"""
from lxml import etree

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import ValidationError
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestFieldManager(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Layout = cls.env['ncollection.form.layout']
        cls.Layout.nc_ensure_layouts()
        cls.layout = cls.Layout._nc_for('out_invoice')

    def test_every_document_type_has_a_layout_and_a_populated_manager(self):
        types = {code for code, _label in self.Layout._fields['form_type'].selection}
        self.assertEqual(set(self.Layout.search([('company_id', '=', self.env.company.id)]).mapped('form_type')),
                         types)
        for layout in self.Layout.search([('company_id', '=', self.env.company.id)]):
            data = layout.nc_manager_data()
            kinds = {item['kind'] for item in data['items']}
            self.assertIn('field', kinds, layout.form_type)
            if layout.is_move:
                self.assertTrue({'tab', 'line_column'} <= kinds, layout.form_type)

    def test_manager_lists_the_real_customer_invoice_fields_not_helpers(self):
        names = {i['name'] for i in self.layout.nc_manager_data()['items'] if i['kind'] == 'field'}
        self.assertTrue({'partner_id', 'invoice_date', 'invoice_date_due', 'journal_id', 'currency_id',
                         'invoice_payment_term_id'} <= names)
        # smart buttons, alerts, helpers and line tables are not form fields a user arranges
        self.assertFalse(names & {'move_type', 'state', 'alerts', 'invoice_line_ids', 'line_ids', 'payment_count'})
        labels = {i['name']: i['original_label'] for i in self.layout.nc_manager_data()['items']}
        self.assertEqual(labels['partner_id'], 'Customer')

    def test_save_reaches_the_form_the_web_client_loads(self):
        data = self.layout.nc_manager_data()
        rows = [{'kind': i['kind'], 'name': i['name'], 'label': i['label'], 'hidden': i['hidden'],
                 'default_value': i['default_value']} for i in data['items']]
        for row in rows:
            if row['name'] == 'invoice_user_id':
                row['label'], row['hidden'] = 'Account Manager', False
            if row['name'] == 'team_id':
                row['hidden'] = True
        self.layout.nc_manager_save(rows)
        action = self.env.ref('account.action_move_out_invoice_type')
        # exactly what the web client sends: NO default_move_type in the context, the action id in the options
        views = self.env['account.move'].with_context(default_move_type=None).get_views(
            [(False, 'form')], {'action_id': action.id, 'toolbar': True, 'load_filters': True})
        arch = etree.fromstring(views['views']['form']['arch'])
        self.assertIn('Account Manager', [n.get('string') for n in arch.xpath("//field[@name='invoice_user_id']")])
        self.assertIn('1', [n.get('invisible') for n in arch.xpath("//field[@name='team_id']")])

    def test_protected_field_cannot_be_hidden_and_unknown_field_is_refused(self):
        rows = [{'kind': 'field', 'name': 'partner_id', 'label': '', 'hidden': True, 'default_value': ''}]
        with self.assertRaises(ValidationError):
            self.layout.nc_manager_save(rows)
        with self.assertRaises(ValidationError):
            self.layout.nc_manager_save([{'kind': 'field', 'name': 'not_a_field', 'hidden': False}])

    def test_reset_restores_the_standard_form(self):
        rows = [{'kind': i['kind'], 'name': i['name'], 'label': 'X' if i['name'] == 'invoice_user_id' else '',
                 'hidden': False, 'default_value': ''} for i in self.layout.nc_manager_data()['items']]
        self.layout.nc_manager_save(rows)
        self.layout.action_reset_layout()
        self.assertFalse(self.layout.item_ids)
        self.assertFalse(any(i['label'] for i in self.layout.nc_manager_data()['items']))


@tagged('post_install', '-at_install')
class TestPlaceholderLines(AccountTestInvoicingCommon):

    def _vals(self, lines):
        return {'move_type': 'out_invoice', 'partner_id': self.partner_a.id, 'invoice_line_ids': lines}

    def test_untouched_default_lines_are_never_stored(self):
        lines = [Command.create({'display_type': 'product', 'nc_placeholder': True}) for _i in range(3)]
        lines.insert(1, Command.create({'product_id': self.product_a.id, 'price_unit': 100.0, 'quantity': 2}))
        move = self.env['account.move'].create(self._vals(lines))
        product_lines = move.invoice_line_ids.filtered(lambda line: line.display_type == 'product')
        self.assertEqual(len(product_lines), 1)
        self.assertEqual(move.amount_untaxed, 200.0)
        move.action_post()
        self.assertEqual(move.state, 'posted')
        self.assertEqual(len(move.line_ids.filtered(lambda line: line.display_type == 'product')), 1)

    def test_a_line_the_user_typed_into_is_kept(self):
        # the client clears the flag on any edit; even a still-flagged line WITH a product is kept (never silently lost)
        lines = [Command.create({'display_type': 'product', 'nc_placeholder': True, 'product_id': self.product_a.id,
                                 'price_unit': 10.0}),
                 Command.create({'display_type': 'product', 'name': 'Typed description', 'price_unit': 5.0})]
        move = self.env['account.move'].create(self._vals(lines))
        self.assertEqual(len(move.invoice_line_ids), 2)

    def test_write_drops_untouched_lines_too(self):
        move = self.env['account.move'].create(self._vals([
            Command.create({'product_id': self.product_a.id, 'price_unit': 50.0})]))
        move.write({'invoice_line_ids': [Command.create({'display_type': 'product', 'nc_placeholder': True})]})
        self.assertEqual(len(move.invoice_line_ids), 1)
        self.assertEqual(move.amount_untaxed, 50.0)
