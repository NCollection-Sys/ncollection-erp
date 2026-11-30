# -*- coding: utf-8 -*-
"""Deleting contacts: who may, and what can never be deleted (as real users, never the superuser)."""
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestContactDelete(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from odoo.addons.ncollection_core.hooks import _sync_role_implications
        _sync_role_implications(cls.env)
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'Delete Test Company B'})
        companies = [(6, 0, cls.company_a.ids)]
        cls.owner = new_test_user(cls.env, 'del_owner', groups='base.group_user,ncollection_core.group_role_owner',
                                  company_id=cls.company_a.id, company_ids=companies)
        cls.plain = new_test_user(cls.env, 'del_plain', groups='base.group_user',
                                  company_id=cls.company_a.id, company_ids=companies)
        cls.Partner = cls.env['res.partner']

    def _contact(self, **vals):
        vals.setdefault('name', 'Unused Contact')
        vals.setdefault('company_id', self.company_a.id)
        return self.Partner.create(vals)

    def test_the_owner_holds_odoo_own_delete_right_and_no_technical_group(self):
        self.assertTrue(self.owner.has_group('base.group_partner_manager'))
        self.assertTrue(self.Partner.with_user(self.owner).has_access('unlink'))
        self.assertFalse(self.owner.has_group('base.group_system'))
        self.assertFalse(self.owner.has_group('base.group_erp_manager'))

    def test_the_owner_deletes_one_and_several_unused_contacts(self):
        one = self._contact()
        one.with_user(self.owner).unlink()
        self.assertFalse(one.exists())
        several = self._contact(name='U1') | self._contact(name='U2') | self._contact(name='U3')
        several.with_user(self.owner).unlink()
        self.assertFalse(several.exists())

    def test_archive_stays_available(self):
        contact = self._contact()
        contact.with_user(self.owner).action_archive()
        self.assertFalse(contact.active)
        contact.with_user(self.owner).action_unarchive()
        self.assertTrue(contact.active)

    def test_a_user_without_the_right_is_refused(self):
        contact = self._contact()
        self.assertFalse(self.Partner.with_user(self.plain).has_access('unlink'))
        with self.assertRaises(AccessError):
            contact.with_user(self.plain).unlink()
        self.assertTrue(contact.exists())

    def test_a_contact_of_another_company_is_refused(self):
        other = self._contact(company_id=self.company_b.id)
        with self.assertRaises(AccessError):
            other.with_user(self.owner).unlink()
        self.assertTrue(other.exists())

    def test_a_contact_linked_to_a_user_is_refused_with_archive_advice(self):
        contact = self.owner.partner_id
        with self.assertRaises(UserError) as caught:
            contact.with_user(self.owner).unlink()
        self.assertIn('Archive', str(caught.exception))
        self.assertTrue(contact.exists())

    def test_a_contact_on_an_accounting_record_is_refused_and_nothing_changes(self):
        if 'account.move' not in self.env:
            return  # Contacts without Accounting: nothing accounting can block (CI installs Accounting)
        contact = self._contact(name='Has Entry')
        journal = self.env['account.journal'].create({'name': 'Delete Test', 'code': 'DELT', 'type': 'general'})
        move = self.env['account.move'].create({'move_type': 'entry', 'journal_id': journal.id,
                                                'partner_id': contact.id})
        with self.assertRaises(UserError) as caught:
            (contact | self._contact(name='Free')).with_user(self.owner).unlink()
        self.assertIn('Archive', str(caught.exception))
        self.assertTrue(contact.exists())
        self.assertEqual(move.partner_id, contact)

    def test_a_record_of_another_company_still_blocks(self):
        """The blocker check sees records the deleting user cannot read: the deletion is refused, not forced."""
        if 'account.move' not in self.env:
            return
        contact = self._contact(name='Shared', company_id=False)
        journal = self.env['account.journal'].create({'name': 'B Journal', 'code': 'DELB', 'type': 'general',
                                                      'company_id': self.company_b.id})
        self.env['account.move'].create({'move_type': 'entry', 'journal_id': journal.id,
                                         'company_id': self.company_b.id,
                                         'partner_id': contact.id})
        with self.assertRaises(UserError):
            contact.with_user(self.owner).unlink()
        self.assertTrue(contact.exists())

    def test_a_company_whose_child_holds_the_invoice_is_refused(self):
        """Deleting the company would detach its child's invoice from its commercial entity: refused."""
        if 'account.move' not in self.env:
            return
        company = self._contact(name='Parent Co', is_company=True)
        child = self._contact(name='Child Person', parent_id=company.id)
        journal = self.env['account.journal'].create({'name': 'Child J', 'code': 'DELC', 'type': 'general'})
        self.env['account.move'].create({'move_type': 'entry', 'journal_id': journal.id, 'partner_id': child.id})
        with self.assertRaises(UserError):
            company.with_user(self.owner).unlink()
        self.assertTrue(company.exists())

    def test_a_contact_with_a_bank_account_is_refused_and_the_account_kept(self):
        """Odoo would delete the bank account with the contact (cascade): refused, Archive offered, nothing lost."""
        contact = self._contact(name='Has Bank')
        bank = self.env['res.partner.bank'].create({'acc_number': 'AE070331234567890123456', 'partner_id': contact.id})
        with self.assertRaisesRegex(UserError, 'Archive'):
            contact.with_user(self.owner).unlink()
        self.assertTrue(contact.exists())
        self.assertTrue(bank.exists())
        bank.active = False                                   # an archived account still protects
        with self.assertRaises(UserError):
            contact.with_user(self.owner).unlink()
        self.assertTrue(bank.exists())

    def test_bulk_delete_with_one_bank_account_deletes_nothing(self):
        free = self._contact(name='Free')
        held = self._contact(name='Held')
        self.env['res.partner.bank'].create({'acc_number': 'BULK-0001', 'partner_id': held.id})
        with self.assertRaises(UserError):
            (free | held).with_user(self.owner).unlink()
        self.assertTrue(free.exists() and held.exists())

    def test_a_contact_with_supplier_prices_is_refused(self):
        if 'product.supplierinfo' not in self.env:
            return
        contact = self._contact(name='Supplier')
        product = self.env['product.template'].create({'name': 'Delete Test Product'})
        self.env['product.supplierinfo'].create({'partner_id': contact.id, 'product_tmpl_id': product.id})
        with self.assertRaises(UserError):
            contact.with_user(self.owner).unlink()
        self.assertTrue(contact.exists())

    def test_archiving_a_contact_with_a_bank_account_works(self):
        contact = self._contact(name='Archive Bank')
        self.env['res.partner.bank'].create({'acc_number': 'ARCH-0001', 'partner_id': contact.id})
        contact.with_user(self.owner).action_archive()
        self.assertFalse(contact.active)
