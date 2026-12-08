import io

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_contacts')
class TestContactProduct(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        T = cls.env['product.template']
        cls.chair = T.create({'name': 'Office Chair', 'default_code': 'CH-01'})
        cls.desk1 = T.create({'name': 'Desk', 'default_code': 'DK-01'})
        cls.desk2 = T.create({'name': 'Desk', 'default_code': 'DK-02'})

    def _import(self, rows):
        import csv
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(['Name*', 'Email', 'Product'])
        writer.writerows(rows)
        wiz = self.env['base_import.import'].create({
            'res_model': 'res.partner', 'file': buf.getvalue().encode(), 'file_type': 'text/csv',
            'file_name': 'contacts.csv'})
        opts = {'has_headers': True, 'quoting': '"', 'separator': ',', 'encoding': 'utf-8'}
        return wiz.execute_import(['name', 'email', 'nc_product_id'], ['Name*', 'Email', 'Product'], opts)

    def test_import_by_code_and_name(self):
        res = self._import([['P1', 'p1@example.com', 'CH-01'], ['P2', 'p2@example.com', 'office chair'],
                            ['P3', 'p3@example.com', 'DK-02']])
        self.assertFalse([m for m in res['messages'] if m['type'] == 'error'], res['messages'])
        P = self.env['res.partner']
        self.assertEqual(P.search([('name', '=', 'P1')]).nc_product_id, self.chair)
        self.assertEqual(P.search([('name', '=', 'P2')]).nc_product_id, self.chair)
        self.assertEqual(P.search([('name', '=', 'P3')]).nc_product_id, self.desk2)

    def test_ambiguous_and_unknown_are_reported_not_dropped(self):
        before = self.env['product.template'].search_count([])
        res = self._import([['P4', 'p4@example.com', 'Desk'], ['P5', 'p5@example.com', 'Nonexistent Widget']])
        errors = ' '.join(m['message'] for m in res['messages'] if m['type'] == 'error')
        self.assertIn('matches several products', errors)
        self.assertIn('No product', errors)
        self.assertFalse(self.env['res.partner'].search([('name', 'in', ['P4', 'P5'])]), 'nothing half-imported')
        self.assertEqual(self.env['product.template'].search_count([]), before, 'no product created')

    def test_template_has_product_after_owner(self):
        self.assertIn('ncollection_contacts_product', self.env['res.partner'].get_import_templates()[0]['template'])


@tagged('post_install', '-at_install')
class TestImportTemplatesRpc(TransactionCase):

    def test_import_button_dispatches_without_record_ids(self):
        """N06 (production, fresh.atlas-core.io 2026-12-08): the Contacts Import button calls get_import_templates
        with NO record ids. This override had lost Odoo's @api.model, so the RPC dispatcher read args[0] as ids:
        IndexError -> RPC_ERROR -> OwlError, and the import never opened."""
        from odoo.service.model import call_kw
        templates = call_kw(self.env['res.partner'], 'get_import_templates', [], {})
        self.assertEqual(templates[0]['template'],
                         '/ncollection_contacts_product/static/xls/contacts_import_template.xlsx')
