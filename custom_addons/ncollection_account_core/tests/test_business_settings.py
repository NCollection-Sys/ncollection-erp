# -*- coding: utf-8 -*-
"""Option A: the workspace Owner changes the accounting business settings and Accounting Defaults through the
Workspace Administration Center - applied where Odoo stores them, validated, own company only - while Odoo's General
Settings, a field outside the allowlist and another company's records stay refused."""
from odoo.exceptions import AccessError, ValidationError
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import new_test_user, tagged


def _assert_settings_guarded(case, user):
    """Requirement 03 (approved by both owners): a workspace administrator opens Odoo's own settings (guarded,
    never base.group_system) and any app switch is refused at the server."""
    from odoo.exceptions import UserError
    settings = case.env['res.config.settings'].with_user(user)
    settings.create({})
    switch = next(name for name in settings._fields if name.startswith('module_'))
    current = settings.sudo().default_get([switch]).get(switch)
    with case.assertRaises(UserError):
        settings.create({switch: not current})


@tagged('post_install', '-at_install')
class TestAccountingBusinessSettings(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        common = {'company_id': company.id, 'company_ids': [(6, 0, company.ids)]}
        cls.owner = new_test_user(
            cls.env, login='bs_owner',
            groups='base.group_user,ncollection_core.group_role_owner,account.group_account_user', **common)
        cls.clerk = new_test_user(cls.env, login='bs_clerk', groups='base.group_user,account.group_account_user',
                                  **common)
        cls.sale_tax = cls.env['account.tax'].create({'name': 'BS Sale 7', 'amount': 7, 'type_tax_use': 'sale'})
        cls.purchase_tax = cls.env['account.tax'].create(
            {'name': 'BS Purchase 7', 'amount': 7, 'type_tax_use': 'purchase'})

    def _settings(self, user=None, **vals):
        return self.env['ncollection.business.settings'].with_user(user or self.owner).create(vals)

    def test_the_owner_changes_accounting_settings_and_they_persist(self):
        self.env.company.qr_code = False
        self._settings(sale_tax_id=self.sale_tax.id, purchase_tax_id=self.purchase_tax.id, qr_code=True,
                       tax_calculation_rounding_method='round_globally', group_cash_rounding=True,
                       use_invoice_terms=True).action_nc_save()
        company = self.env.company
        self.assertEqual(company.account_sale_tax_id, self.sale_tax)
        self.assertEqual(company.account_purchase_tax_id, self.purchase_tax)
        self.assertTrue(company.qr_code)
        self.assertEqual(company.tax_calculation_rounding_method, 'round_globally')
        self.assertIn(self.env.ref('account.group_cash_rounding'), self.env.ref('base.group_user').implied_ids)
        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param('account.use_invoice_terms'), 'True')
        again = self._settings()            # a fresh form reads the saved values back
        self.assertEqual(again.sale_tax_id, self.sale_tax)
        self.assertTrue(again.qr_code and again.group_cash_rounding and again.use_invoice_terms)
        # and a feature can be switched off again
        self._settings(group_cash_rounding=False).action_nc_save()
        self.assertNotIn(self.env.ref('account.group_cash_rounding'), self.env.ref('base.group_user').implied_ids)

    def test_a_purchase_tax_is_never_the_default_sales_tax(self):
        with self.assertRaises(ValidationError):
            self._settings(sale_tax_id=self.purchase_tax.id).action_nc_save()

    def test_another_companys_tax_or_account_is_refused(self):
        other = self.setup_other_company()
        foreign_tax = self.env['account.tax'].create({
            'name': 'Foreign', 'amount': 5, 'type_tax_use': 'sale', 'company_id': other['company'].id})
        with self.assertRaises(ValidationError):
            self._settings(sale_tax_id=foreign_tax.id).action_nc_save()
        with self.assertRaises(ValidationError):
            self.env.company.with_user(self.owner).write({'income_account_id': other['default_account_revenue'].id})

    def test_a_client_sent_company_is_ignored(self):
        other = self.setup_other_company()['company']
        self.env.company.qr_code = False
        other.qr_code = False
        self._settings(company_id=other.id, qr_code=True).action_nc_save()
        self.assertTrue(self.env.company.qr_code)
        self.assertFalse(other.qr_code)

    def test_accounting_defaults_save_through_the_company_delegation(self):
        account = self.company_data['default_account_revenue']
        self.env.company.with_user(self.owner).write({'income_account_id': account.id})
        self.assertEqual(self.env.company.income_account_id, account)
        with self.assertRaises(AccessError):      # not in the list: the native access check refuses it
            self.env.company.with_user(self.owner).write({'currency_id': self.env.ref('base.EUR').id})

    def test_only_a_workspace_administrator_opens_business_settings(self):
        with self.assertRaises(AccessError):
            self._settings(user=self.clerk)
        _assert_settings_guarded(self, self.owner)

    def test_an_invalid_option_is_refused(self):
        # the transient accepts any string; the settings validation refuses it before anything is applied
        with self.assertRaises(ValidationError):
            self._settings(tax_calculation_rounding_method='not_a_method').action_nc_save()


@tagged('post_install', '-at_install')
class TestOwnerAdministersDocumentStamps(AccountTestInvoicingCommon):
    """Option A: the workspace Owner (group_tenant_admin, not base.group_system) still administers every document
    stamp kind, every Print Setting and each document's own Document Stamp switch."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        cls.owner = new_test_user(
            cls.env, login='st_owner',
            groups='base.group_user,ncollection_core.group_role_owner,account.group_account_user',
            company_id=company.id, company_ids=[(6, 0, company.ids)])
        cls.invoice_kind = cls.env.ref('ncollection_account_core.doc_type_customer_invoice')
        cls.other_kind = cls.env['ncollection.document.type'].sudo().create(
            {'name': 'Delivery Slip', 'code': 'st_other'})

    def test_the_owner_switches_a_documents_stamp(self):
        invoice = self.init_invoice('out_invoice', post=True, amounts=[100.0], invoice_date='2026-03-01')
        self.assertTrue(invoice.with_user(self.owner).nc_stamp_mode_editable)
        invoice.with_user(self.owner).write({'nc_stamp_mode': 'off'})
        self.assertEqual(invoice.nc_stamp_mode, 'off')
        self.assertEqual(invoice.state, 'posted')

    def test_the_owner_creates_stamps_for_any_kind_and_changes_print_settings(self):
        from odoo.addons.ncollection_branding.tests.test_document_stamp import _b64, _png
        stamp = self.env['ncollection.document.stamp'].with_user(self.owner).create({
            'name': 'Owner stamp', 'company_id': self.env.company.id, 'image': _b64(_png()),
            'document_type_ids': [(6, 0, (self.invoice_kind | self.other_kind).ids)]})
        self.assertTrue(stamp)
        self.invoice_kind.with_user(self.owner).write({'nc_show_stamp': False})
        self.assertFalse(self.invoice_kind.nc_show_stamp)
