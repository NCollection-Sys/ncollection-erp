# -*- coding: utf-8 -*-
"""R12 (release twelve): the document-centric Audit Log.

One list row per MASTER document; a version = one SAVE (transaction time + HTTP request, not the timestamp alone);
a payment's journal entry belongs to the payment's history; old events receive their master by migration; raw events
stay one row each ("All Events"). ``_tick`` gives each step its own transaction time, as separate requests would."""
import importlib.util
import os
from datetime import timedelta

from odoo import Command, fields
from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestDocumentCentricAudit(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ncollection.audit.policy']._nc_seed_policies()
        cls.Log = cls.env['auditlog.log'].sudo()
        cls.Service = cls.env['ncollection.audit.service']
        cls.company = cls.env.company
        cls.journal = cls.env['account.journal'].search(
            [('type', '=', 'sale'), ('company_id', '=', cls.company.id)], limit=1)
        cls.income = cls.env['account.account'].search(
            [('company_ids', 'in', cls.company.id), ('account_type', '=', 'income')], limit=1)
        cls.partner = cls.env['res.partner'].create({'name': 'R12 Customer'})
        cls.accountant = new_test_user(
            cls.env, 'au_r12_acc', groups='account.group_account_manager,auditlog.group_auditlog_manager',
            company_id=cls.company.id, company_ids=[(6, 0, cls.company.ids)])

    def setUp(self):
        super().setUp()
        self._clock = fields.Datetime.now() - timedelta(hours=1)
        self._stamped = 0
        self.env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM auditlog_log")
        self._stamped = self.env.cr.fetchone()[0]

    def _tick(self):
        self.env.flush_all()
        self._clock += timedelta(seconds=10)
        self.env.cr.execute("UPDATE auditlog_log SET create_date = %s WHERE id > %s", (self._clock, self._stamped))
        self.env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM auditlog_log")
        self._stamped = self.env.cr.fetchone()[0]
        self.env.invalidate_all()

    def _invoice(self):
        invoice = self.env['account.move'].with_user(self.accountant).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'journal_id': self.journal.id,
            'invoice_line_ids': [Command.create({'name': 'Line A', 'quantity': 1, 'price_unit': 100,
                                                 'account_id': self.income.id, 'tax_ids': [Command.clear()]})]})
        self._tick()
        return invoice

    def test_one_save_is_one_version_with_all_its_events(self):
        invoice = self._invoice()                                   # header + line: ONE save
        line = invoice.invoice_line_ids
        invoice.with_user(self.accountant).write({'invoice_line_ids': [Command.update(line.id, {'price_unit': 120})]})
        self._tick()
        invoice.with_user(self.accountant).write({'invoice_line_ids': [
            Command.update(line.id, {'price_unit': 150}),
            Command.create({'name': 'Line B', 'quantity': 2, 'price_unit': 10, 'account_id': self.income.id,
                            'tax_ids': [Command.clear()]})]})
        self._tick()
        versions = self.Service.nc_audit_history('account.move', invoice.id)['versions']
        self.assertEqual(len(versions), 3, 'create, edit, edit: three saves')
        self.assertGreaterEqual(versions[0]['events'], 1, 'the creation is one save')
        self.assertGreaterEqual(versions[2]['events'], 1, 'a line changed and a line added in one save = one version')
        raw = self.Log.search([('nc_master_model', '=', 'account.move'), ('nc_master_res_id', '=', invoice.id)])
        self.assertEqual(sum(v['events'] for v in versions), len(raw), 'every raw event is kept, none merged away')

    def test_same_second_different_requests_are_two_versions(self):
        """Not timestamp-only: two saves that share a transaction time but came from two HTTP requests."""
        invoice = self._invoice()
        line = invoice.invoice_line_ids
        invoice.with_user(self.accountant).write({'invoice_line_ids': [Command.update(line.id, {'price_unit': 110})]})
        self.env.flush_all()
        self.env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM auditlog_log")
        first_end = self.env.cr.fetchone()[0]
        invoice.with_user(self.accountant).write({'invoice_line_ids': [Command.update(line.id, {'price_unit': 130})]})
        self._tick()                                                # both edits: the same create_date
        Request = self.env['auditlog.http.request'].sudo()
        r1, r2 = Request.create({'name': '/r12/one'}), Request.create({'name': '/r12/two'})
        logs = self.Log.search([('nc_master_model', '=', 'account.move'), ('nc_master_res_id', '=', invoice.id),
                                ('method', '=', 'write')], order='id')
        self.assertEqual(len(set(logs.mapped('create_date'))), 1)
        logs.filtered(lambda log: log.id <= first_end).write({'http_request_id': r1.id})
        logs.filtered(lambda log: log.id > first_end).write({'http_request_id': r2.id})
        versions = self.Service.nc_audit_history('account.move', invoice.id)['versions']
        self.assertEqual(len(versions), 3)

    def test_document_list_has_one_row_per_document(self):
        first, second = self._invoice(), self._invoice()
        first.with_user(self.accountant).write({
            'invoice_line_ids': [Command.update(first.invoice_line_ids.id, {'price_unit': 140})]})
        self._tick()
        result = self.Service.nc_audit_documents({}, 0, 200)
        mine = [r for r in result['rows'] if r['master_model'] == 'account.move'
                and r['master_res_id'] in (first.id, second.id)]
        self.assertEqual(len(mine), 2, 'one row per document, not one per event')
        by_id = {r['master_res_id']: r for r in mine}
        self.assertEqual(by_id[first.id]['versions'], 2)
        self.assertEqual(by_id[second.id]['versions'], 1)
        self.assertGreater(by_id[first.id]['events'], by_id[second.id]['events'], 'the edit adds events, not rows')
        self.assertEqual(result['rows'][0]['master_res_id'], first.id, 'newest activity first')
        events = self.Service.nc_audit_search({}, 0, 200)
        self.assertGreater(events['total'], result['total'], '"All Events" still lists every raw event')

    def test_master_named_after_itself_when_only_its_lines_are_audited(self):
        """In the full module set the invoice header is not in auditlog (#431): the row must still read as the
        invoice, never as the name of its last line."""
        invoice = self._invoice()
        self.Log.search([('model_model', '=', 'account.move'), ('res_id', '=', invoice.id)]).unlink()
        rows = [r for r in self.Service.nc_audit_documents({}, 0, 200)['rows']
                if r['master_model'] == 'account.move' and r['master_res_id'] == invoice.id]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['document'], invoice.display_name)
        self.assertNotEqual(rows[0]['document'], 'Line A')
        history = self.Service.nc_audit_history('account.move', invoice.id)
        self.assertEqual(history['document'], invoice.display_name)
        self.assertEqual(history['type'], rows[0]['type'])

    def test_master_identity_is_hidden_from_a_reader_who_cannot_open_it(self):
        invoice = self._invoice()
        outsider = new_test_user(self.env, 'au_r12_out', groups='base.group_user,auditlog.group_auditlog_user',
                                 company_id=self.company.id, company_ids=[(6, 0, self.company.ids)])
        self.assertFalse(invoice.with_user(outsider).has_access('read'))
        name, _label = self.Service.with_user(outsider)._nc_master_identity(
            'account.move', invoice.id, self.Log.browse())
        self.assertEqual(name, '#%s' % invoice.id, 'no invoice number for a reader who may not open the invoice')
        name, _label = self.Service.with_user(self.accountant)._nc_master_identity(
            'account.move', invoice.id, self.Log.browse())
        self.assertEqual(name, invoice.display_name)

    def test_payment_entry_belongs_to_the_payment(self):
        payment = self.env['account.payment'].create({
            'payment_type': 'inbound', 'partner_type': 'customer', 'partner_id': self.partner.id, 'amount': 75.0})
        payment.action_post()
        self.env.flush_all()
        self.assertTrue(payment.move_id)
        self.assertEqual(self.Log._nc_master_of('account.move', payment.move_id.id), ('account.payment', payment.id))
        invoice = self._invoice()
        self.assertEqual(self.Log._nc_master_of('account.move', invoice.id), ('account.move', invoice.id))

    def test_migration_backfills_master_idempotently(self):
        invoice = self._invoice()
        logs = self.Log.search([('nc_master_model', '=', 'account.move'), ('nc_master_res_id', '=', invoice.id)])
        digests = logs.mapped('nc_content_hash')
        self.env.flush_all()
        self.env.cr.execute("UPDATE auditlog_log SET nc_master_model = NULL, nc_master_res_id = NULL WHERE id IN %s",
                            (tuple(logs.ids),))
        path = os.path.join(get_module_path('ncollection_audit'), 'migrations', '19.0.2.5.0', 'post-migrate.py')
        spec = importlib.util.spec_from_file_location('nc_audit_r12_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '19.0.2.4.0')
        migration.migrate(self.env.cr, '19.0.2.4.0')                # a second run changes nothing
        self.env.invalidate_all()
        self.assertEqual(set(logs.mapped('nc_master_model')), {'account.move'})
        self.assertEqual(set(logs.mapped('nc_master_res_id')), {invoice.id})
        self.assertEqual(logs.mapped('nc_content_hash'), digests, 'the tamper digest is untouched')

    def test_a_record_without_a_name_is_shown_by_its_type_not_its_technical_reference(self):
        """R12: Odoo logs a record with no name of its own as "<technical.model>,<id>"; the reader sees its type."""
        from odoo.addons.ncollection_audit.models import audit_values as V
        label = self.env['ir.model']._get('res.partner').name
        self.assertEqual(V.doc_name(self.env, 'res.partner,7', 'res.partner', 7), '%s #7' % label)
        self.assertEqual(V.doc_name(self.env, 'res.partner(7,)', 'res.partner', 7), '%s #7' % label)
        self.assertEqual(V.doc_name(self.env, False, 'res.partner', 7), '%s #7' % label)
        self.assertEqual(V.doc_name(self.env, 'INV/2026/0001', 'account.move', 7), 'INV/2026/0001',
                         'a real name is kept as it is')
        self.assertEqual(V.doc_name(self.env, 'res.partner,8', 'res.partner', 7), 'res.partner,8',
                         'only the record\'s OWN technical reference is replaced')
