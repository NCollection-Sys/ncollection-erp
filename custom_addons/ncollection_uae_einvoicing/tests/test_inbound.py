# -*- coding: utf-8 -*-
"""Inbound e-invoices (models/inbound.py, lib/inbound_parse.py): received document -> at most a DRAFT vendor bill.

The fixture is REAL: the seller company's own engine turns a posted customer invoice into PINT-AE XML, addressed to a
customer whose identifiers are those of a second company (the receiving tenant). That company's ASP (the contract
adapter) then delivers the XML, and the inbound engine processes it as the receiving company."""

import importlib.util
import os
import re
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

import psycopg2
from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.queue_job.exception import RetryableJobError
from odoo.addons.queue_job.tests.common import trap_jobs

from ..lib import adapter_contract as contract
from ..lib import inbound_parse, validator
from . import fake_adapter
from .common import EInvoiceCase, use_connection

BUYER_TIN, BUYER_TRN = '1345678901', '134567890123003'
SELLER_TIN, SELLER_TRN = '1987654321', '198765432102003'


class InboundCase(EInvoiceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # the seller company's own partner is scoped to it, so only the receiving company's suppliers can match
        cls.company.partner_id.sudo().write({'company_id': cls.company.id})
        cls.tenant = cls._company('Receiving Tenant LLC', tin=BUYER_TIN, trn=BUYER_TRN, registry='112345679000001')
        cls.env['res.currency'].sudo().search([('name', '=', 'AED')]).write({'active': True})
        cls.provider = cls.env['ncollection.einvoice.provider'].sudo().create(
            {'name': 'Fake ASP (tenant)', 'company_id': cls.tenant.id})
        use_connection(cls.provider, fake_adapter.FakeAdapter)
        cls.supplier = cls.env['res.partner'].create({
            'name': 'EInv Seller Co', 'company_type': 'company', 'company_id': cls.tenant.id,
            'nc_trn': SELLER_TRN, 'country_id': cls.ae.id})
        cls.purchase_tax = cls.env['account.tax'].create({
            'name': 'Purchase 5% (inbound test)', 'amount': 5.0, 'type_tax_use': 'purchase',
            'company_id': cls.tenant.id})
        cls.env['ncollection.einvoice.tax.map'].create(
            {'company_id': cls.tenant.id, 'tax_id': cls.purchase_tax.id, 'pint_category': 'S'})
        cls.tenant_config = cls.env['ncollection.einvoice.config'].create(
            {'company_id': cls.tenant.id, 'enabled': True, 'default_payment_means_code': '10'})

    def setUp(self):
        super().setUp()
        self.adapter = fake_adapter.FakeAdapter(self.provider, lambda name: 'secret')
        for target in ('_nc_adapter',):
            patcher = patch.object(type(self.env['ncollection.einvoice']), target,
                                   lambda rec, provider: self.adapter)
            patcher.start()
            self.addCleanup(patcher.stop)
        official = patch.object(type(self.env['ncollection.einvoice.inbound']), '_nc_official_check',
                                lambda rec, xml, kind, profile=None: [])
        official.start()
        self.official = official
        self.addCleanup(official.stop)

    def _xml(self, move=None, **vals):
        record = self._einvoice(move or self._invoice(), **vals)
        record.action_prepare()
        record.action_generate_xml()
        return record.xml_attachment_id.raw

    def _receive(self, xml, document_id='IN-1', message_id=None, receiver='0235:' + BUYER_TIN):
        self.adapter.receive(document_id, xml, message_id=message_id, receiver_endpoint=receiver)
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs():
            record = Inbound._nc_receive(self.provider, document_id)
            record._nc_process()
        return record

    def _bills(self):
        return self.env['account.move'].sudo().search(
            [('nc_inbound_id', '!=', False), ('company_id', '=', self.tenant.id)])

    def _flush_every_write(self):
        """What OCA auditlog's ``write_full`` does on a model it audits: every write reaches the database at once
        (``flush_recordset``), instead of when the ORM next flushes. The full CI matrix found duplicate handling
        crashing under exactly that; emulated here so the guard holds whether or not auditlog is installed."""
        Inbound = type(self.env['ncollection.einvoice.inbound'])
        write = Inbound.write

        def flushed_write(record, vals):
            result = write(record, vals)
            record.flush_recordset()
            return result
        return patch.object(Inbound, 'write', flushed_write)


@tagged('post_install', '-at_install')
class TestInboundHappyPath(InboundCase):

    def test_a_valid_invoice_becomes_a_draft_vendor_bill(self):
        record = self._receive(self._xml())
        self.assertEqual(record.state, 'bill_created', record.reason)
        bill = record.bill_id
        self.assertEqual(bill.state, 'draft', 'NEVER posted automatically')
        self.assertEqual(bill.move_type, 'in_invoice')
        self.assertEqual(bill.company_id, self.tenant)
        self.assertEqual(bill.partner_id, self.supplier)
        self.assertEqual(bill.ref, record.invoice_number)
        self.assertEqual(bill.currency_id.name, 'AED')
        self.assertEqual(bill.invoice_date, record.issue_date)
        self.assertAlmostEqual(bill.amount_untaxed, 200.0)
        self.assertAlmostEqual(bill.amount_tax, 10.0)
        self.assertEqual(bill.invoice_line_ids.tax_ids, self.purchase_tax)
        self.assertEqual(bill.nc_inbound_id, record, 'the bill is traceable to the received e-invoice')
        self.assertIn(record.asp_document_id, bill.narration)
        self.assertEqual(record.match_basis, 'trn')
        self.assertEqual(record.history_ids.mapped('to_state'),
                         ['received', 'validating', 'matching', 'ready', 'bill_created'])

    def test_the_xml_is_archived_with_its_digest(self):
        xml = self._xml()
        record = self._receive(xml)
        self.assertEqual(record.xml_attachment_id.raw, xml)
        self.assertEqual(record.xml_sha256, __import__('hashlib').sha256(xml).hexdigest())

    def test_a_credit_note_becomes_a_draft_refund_referencing_its_invoice(self):
        original = self._invoice(invoice_date=date(2026, 10, 1), invoice_date_due=date(2026, 10, 31))
        refund = self._invoice(move_type='out_refund', reversed_entry_id=original.id,
                               invoice_date=date(2026, 10, 5), invoice_date_due=date(2026, 10, 5))
        record = self._receive(self._xml(refund, credit_reason='DL8.61.1.E'))
        self.assertEqual(record.state, 'bill_created', record.reason)
        self.assertEqual(record.bill_id.move_type, 'in_refund')
        self.assertEqual(record.bill_id.state, 'draft')
        self.assertTrue(record.billing_reference)

    def test_a_changed_supplier_name_with_the_same_trn_still_matches(self):
        xml = self._xml().replace(b'EInv Seller Co', b'EInv Seller Co (renamed)')
        record = self._receive(xml)
        self.assertEqual(record.partner_id, self.supplier)
        self.assertEqual(record.state, 'bill_created', record.reason)


@tagged('post_install', '-at_install')
class TestInboundDuplicates(InboundCase):

    def test_the_same_provider_document_twice_is_one_record(self):
        xml = self._xml()
        first = self._receive(xml)
        again = self._receive(xml)
        self.assertEqual(first, again)
        self.assertEqual(len(self._bills()), 1)

    def test_the_same_document_under_a_new_provider_id_is_a_duplicate(self):
        xml = self._xml()
        first = self._receive(xml, 'IN-1')
        second = self._receive(xml, 'IN-2', message_id='other-message')
        self.assertEqual(second.state, 'duplicate')
        self.assertEqual(second.duplicate_of_id, first)
        self.assertFalse(second.bill_id)
        self.assertEqual(len(self._bills()), 1, 'no duplicate accounting document')

    def test_a_duplicate_is_classified_when_every_write_reaches_the_database_at_once(self):
        xml = self._xml()
        first = self._receive(xml, 'IN-1')
        with self._flush_every_write():
            second = self._receive(xml, 'IN-2', message_id='other-message')
        self.assertEqual((second.state, second.duplicate_of_id, second.domain_key),
                         ('duplicate', first, first.domain_key))
        self.assertEqual(second.history_ids.sorted('id')[-1:].to_state, 'duplicate')
        self.assertFalse(second.bill_id)
        self.assertEqual(len(self._bills()), 1, 'no duplicate accounting document')

    def test_a_concurrent_duplicate_is_classified_when_every_write_reaches_the_database_at_once(self):
        """The race path: the lookup sees no original (another worker has not committed yet), the database index
        refuses the identity, and the row must still end as a duplicate of the original."""
        xml = self._xml()
        first = self._receive(xml, 'IN-1')
        Inbound = type(self.env['ncollection.einvoice.inbound'])
        search = Inbound.search
        missed = []

        def search_missing_the_original_once(model, domain, *args, **kwargs):
            if not missed and ('state', '!=', 'duplicate') in domain and any(
                    isinstance(term, tuple) and term[0] == 'id' for term in domain):
                missed.append(True)
                return model.browse()
            return search(model, domain, *args, **kwargs)
        with self._flush_every_write(), patch.object(Inbound, 'search', search_missing_the_original_once), \
                mute_logger('odoo.sql_db'):
            second = self._receive(xml, 'IN-2', message_id='other-message')
        self.assertTrue(missed, 'the race path was not exercised')
        self.assertEqual((second.state, second.duplicate_of_id), ('duplicate', first))
        self.assertEqual(second.reason, 'concurrent delivery')
        self.assertEqual(len(self._bills()), 1, 'no duplicate accounting document')

    def test_a_callback_racing_a_poll_fetches_once(self):
        xml = self._xml()
        self.adapter.receive('IN-R', xml)
        event = contract.CallbackEvent(kind='inbound', status='received', correlation_id=None,
                                       asp_document_id='IN-R', occurred_at=None, message_id='cb-1')
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs() as trap:
            self.env['ncollection.einvoice.event']._nc_ingest(self.provider, [event], 'callback')
            Inbound._nc_job_poll(self.provider.id)
            self.env['ncollection.einvoice.event']._nc_ingest(self.provider, [event], 'callback')
        trap.assert_jobs_count(1, only=Inbound._nc_job_fetch)  # identity key collapses the second enqueue
        with trap_jobs():
            Inbound._nc_job_fetch(self.provider.id, 'IN-R')
            Inbound._nc_job_fetch(self.provider.id, 'IN-R')  # the worker retried / restarted
            received = Inbound.sudo().search([('asp_document_id', '=', 'IN-R')])
            received._nc_job_process()
            received._nc_job_process()
        self.assertEqual(Inbound.sudo().search_count([('asp_document_id', '=', 'IN-R')]), 1)
        self.assertEqual(len(self._bills()), 1)

    def test_processing_again_after_a_restart_creates_nothing_new(self):
        record = self._receive(self._xml())
        with trap_jobs():
            self.assertEqual(record._nc_process(), 'bill_created')
            self.assertEqual(record._nc_job_process(), 'bill_created')
        self.assertEqual(len(self._bills()), 1)

    def test_the_database_refuses_a_second_bill_for_one_document(self):
        record = self._receive(self._xml())
        with self.assertRaises(psycopg2.errors.UniqueViolation), mute_logger('odoo.sql_db'), \
                self.env.cr.savepoint():
            record.bill_id.sudo().copy({'nc_inbound_id': record.id})
            self.env.flush_all()

    def test_the_database_refuses_a_second_record_of_one_domain_identity(self):
        first = self._receive(self._xml())
        with self.assertRaises(psycopg2.errors.UniqueViolation), mute_logger('odoo.sql_db'), \
                self.env.cr.savepoint():
            self.env['ncollection.einvoice.inbound'].sudo().create({
                'provider_id': self.provider.id, 'company_id': self.tenant.id, 'message_id': 'x',
                'asp_document_id': 'x', 'domain_key': first.domain_key, 'state': 'ready'})
            self.env.flush_all()

    def test_a_locked_record_is_left_to_its_worker(self):
        xml = self._xml()
        self.adapter.receive('IN-L', xml)
        record = self.env['ncollection.einvoice.inbound']._nc_receive(self.provider, 'IN-L')
        with patch.object(type(record), '_nc_lock', lambda self: False):
            self.assertEqual(record._nc_process(), 'locked by another worker')
        self.assertEqual(record.state, 'received')


@tagged('post_install', '-at_install')
class TestInboundValidation(InboundCase):

    def test_malformed_xml_fails_without_a_bill(self):
        record = self._receive(b'<Invoice><broken>')
        self.assertEqual(record.state, 'validation_failed')
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_malformed')
        self.assertFalse(self._bills())

    def test_processing_is_its_own_job_so_the_document_survives_it(self):
        self.adapter.receive('IN-J', self._xml())
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs() as trap:
            self.assertEqual(Inbound._nc_job_fetch(self.provider.id, 'IN-J'), 'received')
        record = Inbound.sudo().search([('asp_document_id', '=', 'IN-J')])
        trap.assert_jobs_count(1, only=record._nc_job_process)
        self.assertEqual(record.state, 'received')
        self.assertTrue(record.xml_attachment_id)

    def test_books_that_refuse_the_bill_send_it_to_a_person(self):
        self.env['account.journal'].sudo().search(
            [('company_id', '=', self.tenant.id), ('type', '=', 'purchase')]).active = False
        record = self._receive(self._xml())
        self.assertEqual((record.state, record.reason_code), ('review', 'NCOLLECTION:inbound_bill_refused'))
        self.assertTrue(record.xml_attachment_id)
        self.assertFalse(self._bills())

    def test_a_document_too_large_to_validate_is_not_retried_for_ever(self):
        xml = self._xml()
        with patch.object(validator, 'MAX_BYTES', len(xml) - 1):
            record = self._receive(xml)
        self.assertEqual((record.state, record.reason_code),
                         ('review', 'NCOLLECTION:inbound_too_large_to_validate'))
        self.assertFalse(record.next_attempt_at)

    def test_another_encoding_is_refused_for_good(self):
        xml = ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE x [<!ENTITY e "x">]>'
               '<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"/>').encode('utf-16')
        with self.assertRaises(inbound_parse.InboundError) as caught:
            inbound_parse.parse(xml)
        self.assertEqual(caught.exception.code, 'encoding')

    def test_a_sender_cannot_claim_the_trn_of_another_supplier(self):
        """Its own endpoint (so the network agrees), the TRN of a supplier this company trusts."""
        forged = self._xml().replace(SELLER_TIN.encode() + b'</cbc:EndpointID>', b'1999999999</cbc:EndpointID>')
        record = self._receive(forged, 'IN-F')
        self.assertEqual((record.state, record.reason_code), ('review', 'NCOLLECTION:inbound_issuer_mismatch'))
        self.assertFalse(record.domain_key, 'the real invoice must not become a duplicate of it')
        self.assertFalse(self._bills())
        # a supplier in a VAT group has a TRN that does not start with its TIN: a person records both, then it passes
        self.supplier.nc_trn = False
        group = self.env['res.partner'].create({
            'name': 'Group member', 'company_type': 'company', 'company_id': self.tenant.id, 'country_id': self.ae.id})
        self.env.cr.execute('UPDATE res_partner SET nc_trn = %s, nc_tin = %s WHERE id = %s',
                            (SELLER_TRN, '1999999999', group.id))
        group.invalidate_recordset()
        with trap_jobs():
            record.sudo().action_reprocess()
            record.sudo()._nc_process()
        self.assertNotEqual(record.reason_code, 'NCOLLECTION:inbound_issuer_mismatch')

    def test_extreme_numbers_and_supplier_text_do_no_harm(self):
        xml = self._xml()
        with self.assertRaises(inbound_parse.InboundError) as caught:
            inbound_parse.parse(re.sub(rb'(<cbc:PayableAmount[^>]*>)[^<]*', rb'\g<1>1E+400', xml))
        self.assertEqual(caught.exception.code, 'bad_amount')
        number = re.search(rb'<cbc:ID>([^<]+)</cbc:ID>', xml).group(1)
        record = self._receive(xml.replace(number, b'&lt;img src=x&gt;', 1), 'IN-H')
        self.assertEqual(record.state, 'bill_created', record.reason)
        self.assertNotIn('<img', str(record.bill_id.narration))
        self.assertIn('&lt;img', str(record.bill_id.narration))

    def test_the_received_xml_cannot_be_altered_or_deleted(self):
        attachment = self._receive(self._xml()).xml_attachment_id.sudo()
        with self.assertRaises(UserError):
            attachment.write({'raw': b'x'})
        with self.assertRaises(UserError):
            attachment.unlink()

    def test_a_doctype_or_entity_is_refused(self):
        xml = (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
               b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">&e;</Invoice>')
        record = self._receive(xml)
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_doctype')
        with self.assertRaises(inbound_parse.InboundError):
            inbound_parse.parse(xml)

    def test_an_official_rule_failure_stops_it(self):
        self.official.stop()
        failing = patch.object(type(self.env['ncollection.einvoice.inbound']), '_nc_official_check',
                               lambda rec, xml, kind, profile=None: ['ibr-193-ae'])
        failing.start()
        self.addCleanup(failing.stop)
        record = self._receive(self._xml())
        self.assertEqual(record.state, 'validation_failed')
        self.assertEqual(record.reason_code, 'OFFICIAL:ibr-193-ae')
        self.assertFalse(self._bills())

    def test_an_unavailable_validator_waits_then_continues(self):
        self.official.stop()
        answers = [None, []]
        waiting = patch.object(type(self.env['ncollection.einvoice.inbound']), '_nc_official_check',
                               lambda rec, xml, kind, profile=None: answers.pop(0))
        waiting.start()
        self.addCleanup(waiting.stop)
        record = self._receive(self._xml())
        self.assertEqual(record.state, 'validating')
        self.assertGreater(record.next_attempt_at, fields.Datetime.now())
        self.assertEqual(record._nc_job_process(), 'not yet')
        record.write({'next_attempt_at': fields.Datetime.now() - timedelta(seconds=1)})
        with trap_jobs():
            record._nc_job_process()
        self.assertEqual(record.state, 'bill_created')

    def _refused(self, xml, document_id, receiver, code):
        """Nothing of a document that is not proven ours may be stored: no record, no attachment, no bill."""
        Inbound, Attachment = self.env['ncollection.einvoice.inbound'].sudo(), self.env['ir.attachment'].sudo()
        before = Inbound.search_count([]), Attachment.search_count([])
        with self.assertRaises(contract.AdapterError) as caught:
            self._receive(xml, document_id, receiver=receiver)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual((Inbound.search_count([]), Attachment.search_count([])), before)
        self.assertFalse(self._bills())

    def test_a_document_of_another_taxpayer_is_never_stored(self):
        stranger = self._partner('Someone Else LLC', tin='1999999999', trn='199999999900003')
        theirs, ours = self._xml(self._invoice(partner=stranger)), self._xml()
        # the provider names us, the document does not; the provider names somebody else; nobody names anyone
        self._refused(theirs, 'IN-A', '0235:' + BUYER_TIN, 'inbound-not-ours')
        self._refused(theirs, 'IN-B', None, 'inbound-not-ours')
        self._refused(ours, 'IN-C', '0235:1999999999', 'inbound-not-ours')
        self._refused(b'<broken', 'IN-D', None, 'inbound-owner-unproven')

    def test_a_company_without_identity_receives_nothing(self):
        xml = self._xml()
        self.tenant.partner_id.write({'nc_tin': False, 'nc_trn': False})
        self._refused(xml, 'IN-E', None, 'inbound-not-ours')

    def test_a_fetch_that_fails_for_a_while_is_asked_again_never_dropped(self):
        Inbound = self.env['ncollection.einvoice.inbound']
        for category, retry_after in ((contract.ErrorCategory.TRANSIENT, 3600),
                                      (contract.ErrorCategory.AUTHENTICATION, None)):
            self.adapter.fetch_inbound = lambda asp_id, c=category, r=retry_after: (_ for _ in ()).throw(
                contract.AdapterError(c, 'x', 'x', retry_after=r))
            with self.assertRaises(RetryableJobError) as caught:
                Inbound._nc_job_fetch(self.provider.id, 'IN-X')
            self.assertGreaterEqual(caught.exception.seconds, retry_after or 900)

    def test_a_foreign_or_vanished_document_ends_quietly_a_broken_one_loudly(self):
        Inbound = self.env['ncollection.einvoice.inbound']
        for code, status, raises in (('not-ours', None, False), ('404', 404, False),
                                     ('inbound-too-large', None, True)):
            self.adapter.fetch_inbound = lambda asp_id, c=code, s=status: (_ for _ in ()).throw(
                contract.AdapterError(contract.ErrorCategory.PERMANENT, c, 'x', s))
            if raises:
                with self.assertRaises(contract.AdapterError):
                    Inbound._nc_job_fetch(self.provider.id, 'IN-X')
            else:
                self.assertIn('not taken', Inbound._nc_job_fetch(self.provider.id, 'IN-X'))

    def test_a_failed_poll_keeps_its_place(self):
        self.provider.write({'nc_inbound_cursor': '3'})
        self.adapter.list_inbound = lambda cursor=None: (_ for _ in ()).throw(
            contract.AdapterError(contract.ErrorCategory.TRANSIENT, '429', 'x', 429, 3600))
        Inbound = self.env['ncollection.einvoice.inbound']
        self.assertIn('poll failed', Inbound._nc_job_poll(self.provider.id))
        self.assertEqual(self.provider.nc_inbound_cursor, '3')
        self.assertTrue(self.provider.nc_inbound_error)
        self.assertGreater(self.provider.nc_inbound_next_at, fields.Datetime.now() + timedelta(minutes=55))
        self.assertFalse(self.provider.nc_inbound_polled_at, 'the last check that WORKED')

    def test_what_is_already_recorded_is_not_fetched_again(self):
        self._receive(self._xml())
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs() as trap:
            Inbound._nc_job_poll(self.provider.id)
        trap.assert_jobs_count(0, only=Inbound._nc_job_fetch)

    def test_wrong_totals_fail(self):
        xml = re.sub(rb'(<cbc:TaxInclusiveAmount currencyID="AED">)[^<]+', rb'\g<1>999.00', self._xml())
        record = self._receive(xml)
        self.assertEqual(record.state, 'validation_failed')
        self.assertIn('inclusive', record.reason)

    def test_a_self_billed_document_naming_us_as_buyer_is_rejected(self):
        """A 389 is issued BY the buyer: one that arrives naming this company as its buyer is not for us to book
        (this company would have issued it). Cycle 3 replaced the earlier 'review' stop; tests/test_self_billing.py
        covers the received self-billed document that becomes a draft customer invoice."""
        xml = self._xml().replace(b'<cbc:InvoiceTypeCode>380<', b'<cbc:InvoiceTypeCode>389<')
        record = self._receive(xml)
        self.assertEqual(record.state, 'rejected')
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_wrong_recipient')
        self.assertFalse(self._bills())

    def test_a_document_whose_digest_disagrees_with_the_provider_is_refused(self):
        xml = self._xml()
        self.adapter.receive('IN-D', xml)
        self.adapter.inbox['IN-D'] = contract.InboundDocument('IN-D', 'm', xml, xml_sha256='0' * 64)
        with self.assertRaises(contract.AdapterError):
            self.env['ncollection.einvoice.inbound']._nc_receive(self.provider, 'IN-D')


@tagged('post_install', '-at_install')
class TestInboundMatching(InboundCase):

    def test_two_documents_under_one_number_are_decided_by_a_manager(self):
        xml = self._xml()
        first = self._receive(xml)
        self.assertEqual(first.state, 'bill_created')
        manager = self._user('inbound_manager', ['ncollection_uae_einvoicing.group_einvoice_manager'],
                             company=self.tenant).with_context(allowed_company_ids=self.tenant.ids)
        uuid = first.document_uuid.encode()
        others = []
        tails = [t for t in b'234' if t != uuid[-1]]  # the number is random: never its own last digit
        for number in (2, 3):
            other = self._receive(xml.replace(uuid, uuid[:-1] + bytes([tails[number - 2]])), 'IN-%d' % number)
            self.assertEqual((other.state, other.reason_code), ('review', 'NCOLLECTION:inbound_conflict'))
            others.append(other)
        self.assertEqual(len(self._bills()), 1)
        clerk = self._user('inbound_clerk', ['ncollection_uae_einvoicing.group_einvoice_user'], company=self.tenant)
        with self.assertRaises(AccessError):
            others[0].with_user(clerk).with_context(allowed_company_ids=self.tenant.ids)._nc_decide('different', 'x')
        Decision = self.env['ncollection.einvoice.inbound.decision'].with_user(manager.id).with_context(
            allowed_company_ids=self.tenant.ids)
        with self.assertRaises(UserError):
            Decision.create({'inbound_id': others[0].id, 'decision': 'different', 'reason': ' '}).action_decide()
        with trap_jobs():
            Decision.create({'inbound_id': others[0].id, 'decision': 'different',
                             'reason': 'numbering restarted'}).action_decide()
            others[0].sudo()._nc_process()
        self.assertEqual((others[0].state, len(self._bills())), ('bill_created', 2))
        self.assertEqual(set(self._bills().mapped('state')), {'draft'})
        Decision.create({'inbound_id': others[1].id, 'decision': 'reject', 'reason': 'a mistake'}).action_decide()
        self.assertEqual((others[1].state, len(self._bills())), ('rejected', 2))

    def test_no_supplier_is_unmatched_and_never_created(self):
        self.supplier.write({'nc_trn': False})
        partners = self.env['res.partner'].sudo().search_count([])
        record = self._receive(self._xml())
        self.assertEqual(record.state, 'unmatched')
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_no_supplier')
        self.assertEqual(self.env['res.partner'].sudo().search_count([]), partners, 'no partner was invented')
        self.supplier.write({'nc_trn': SELLER_TRN})
        accountant = self._user('inbound_reprocessor', ['ncollection_uae_einvoicing.group_einvoice_user'],
                                company=self.tenant)
        with trap_jobs():
            record.with_user(accountant).with_context(allowed_company_ids=self.tenant.ids).action_reprocess()
            record._nc_job_process()
        self.assertEqual(record.state, 'bill_created')

    def test_two_suppliers_with_the_same_trn_are_ambiguous(self):
        self.env['res.partner'].create({'name': 'Twin', 'company_type': 'company', 'company_id': self.tenant.id,
                                        'nc_trn': SELLER_TRN})
        record = self._receive(self._xml())
        self.assertEqual(record.state, 'unmatched')
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_ambiguous_supplier')
        self.assertFalse(self._bills())

    def test_identifiers_pointing_to_different_suppliers_conflict(self):
        self.env['res.partner'].create({'name': 'Other by TIN', 'company_type': 'company',
                                        'company_id': self.tenant.id, 'nc_tin': SELLER_TIN})
        record = self._receive(self._xml())
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_ambiguous_supplier')

    def test_a_name_alone_never_matches(self):
        self.supplier.write({'nc_trn': False})
        self.env['res.partner'].create({'name': 'EInv Seller Co', 'company_type': 'company',
                                        'company_id': self.tenant.id})
        record = self._receive(self._xml())
        self.assertEqual(record.state, 'unmatched')

    def test_an_unmapped_tax_needs_review(self):
        self.env['ncollection.einvoice.tax.map'].search([('tax_id', '=', self.purchase_tax.id)]).unlink()
        record = self._receive(self._xml())
        self.assertEqual(record.state, 'review')
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_tax_unmapped')
        self.assertFalse(self._bills())

    def test_an_inactive_currency_needs_review(self):
        xml = self._xml().replace(b'<cbc:DocumentCurrencyCode>AED<', b'<cbc:DocumentCurrencyCode>XAU<')
        xml = xml.replace(b'currencyID="AED"', b'currencyID="XAU"')
        record = self._receive(xml)
        self.assertEqual(record.state, 'review')
        self.assertEqual(record.reason_code, 'NCOLLECTION:inbound_currency')


@tagged('post_install', '-at_install')
class TestInboundSecurity(InboundCase):

    def test_users_cannot_write_or_create_intake_records(self):
        record = self._receive(self._xml())
        user = self._user('inbound_manager', ['ncollection_uae_einvoicing.group_einvoice_manager'],
                          company=self.tenant)
        with self.assertRaises(UserError):
            record.with_user(user).write({'state': 'ready'})
        with self.assertRaises(UserError):
            self.env['ncollection.einvoice.inbound'].with_user(user).create({
                'provider_id': self.provider.id, 'company_id': self.tenant.id, 'message_id': 'm',
                'asp_document_id': 'a'})
        with self.assertRaises(UserError):
            record.with_user(user).unlink()

    def test_another_company_cannot_see_the_document(self):
        record = self._receive(self._xml())
        outsider = self._user('inbound_outsider', ['ncollection_uae_einvoicing.group_einvoice_manager'],
                              company=self.company)
        self.assertFalse(self.env['ncollection.einvoice.inbound'].with_user(outsider).search(
            [('id', '=', record.id)]))

    def test_a_forged_inbound_callback_announces_nothing(self):
        body = b'{"events": [{"kind": "inbound", "status": "received", "message_id": "f", "asp_document_id": "X"}]}'
        headers = {'X-Fake-Timestamp': str(int(self.adapter.clock())), 'X-Fake-Nonce': 'n',
                   'X-Fake-Signature': fake_adapter.sign('wrong-secret', int(self.adapter.clock()), 'n', body)}
        self.assertFalse(self.adapter.verify_callback(headers, body))

    def test_the_intake_is_always_the_providers_company(self):
        record = self._receive(self._xml())
        self.assertEqual(record.company_id, self.provider.company_id)

    def test_a_document_whose_processing_crashed_can_be_processed_again(self):
        self.adapter.receive('IN-CRASH', self._xml(), receiver_endpoint='0235:' + BUYER_TIN)
        with trap_jobs():
            record = self.env['ncollection.einvoice.inbound']._nc_receive(self.provider, 'IN-CRASH')
            self.assertEqual(record.state, 'received')
            record.action_reprocess()
            record._nc_job_process()
        self.assertEqual(record.state, 'bill_created')

    def test_nothing_is_received_while_the_company_switch_is_off(self):
        self.adapter.receive('IN-OFF', self._xml(), receiver_endpoint='0235:' + BUYER_TIN)
        Inbound = self.env['ncollection.einvoice.inbound']
        with trap_jobs():
            record = Inbound._nc_receive(self.provider, 'IN-OFF')
        self.tenant_config.write({'enabled': False})
        with trap_jobs() as trap:
            self.assertEqual(Inbound._nc_job_poll(self.provider.id), 'switched off')
        trap.assert_jobs_count(0)
        for job in (lambda: Inbound._nc_job_fetch(self.provider.id, 'IN-OTHER'), record._nc_job_process):
            with self.assertRaises(RetryableJobError):
                job()
        self.assertEqual(record.state, 'received')
        self.assertFalse(self._bills())
        self.tenant_config.write({'enabled': True})
        with trap_jobs(), patch.object(type(self.env['ncollection.einvoice']), '_nc_licensed', lambda rec: False):
            self.assertEqual(Inbound._nc_job_poll(self.provider.id), 'switched off')
            with self.assertRaises(RetryableJobError):
                record._nc_job_process()
        record._nc_job_process()
        self.assertEqual(record.state, 'bill_created')

    def test_process_again_does_not_wait_for_a_postponed_job(self):
        self.supplier.write({'nc_trn': False})
        record = self._receive(self._xml())
        record.sudo().write({'next_attempt_at': fields.Datetime.now() + timedelta(hours=1)})
        Job = self.env['queue.job'].sudo()
        domain = [('identity_key', '=', record._nc_process_identity())]
        record._nc_enqueue_process()
        self.assertTrue(Job.search(domain).eta)
        record.action_reprocess()
        job = Job.search(domain)
        self.assertEqual((len(job), job.eta), (1, False), 'one job, due now')
        self.tenant_config.write({'enabled': False})
        with self.assertRaises(UserError), self.env.cr.savepoint():
            record.action_reprocess()
        with trap_jobs() as trap:
            self.env['ncollection.einvoice.inbound']._nc_cron_enqueue()
        self.assertFalse([job for job in trap.enqueued_jobs if self.provider.id in job.args], 'switched off')

    def test_books_that_already_hold_the_document_send_it_to_a_person(self):
        record = self._receive(self._xml())
        bill = record.bill_id
        self.env.flush_all()
        self.env.cr.execute("UPDATE ncollection_einvoice_inbound SET bill_id = NULL, state = 'ready' WHERE id = %s",
                            (record.id,))
        record.invalidate_recordset()
        with mute_logger('odoo.sql_db'):
            record.sudo()._nc_process()
        self.assertEqual((record.state, record.reason_code), ('review', 'NCOLLECTION:inbound_bill_refused'))
        self.assertEqual(self._bills(), bill, 'no second bill')

    def test_the_upgrade_records_where_received_documents_came_from(self):
        self._receive(self._xml())
        self.provider.sudo().write({'nc_inbound_environment': False})
        self.env.flush_all()
        path = os.path.join(os.path.dirname(__file__), '..', 'migrations', '19.0.1.6.0', 'post-migrate.py')
        spec = importlib.util.spec_from_file_location('nc_einv_post_migrate', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for _twice in range(2):
            module.migrate(self.env.cr, '19.0.1.5.0')
            self.env.invalidate_all()
            self.assertEqual(self.provider.nc_inbound_environment, fake_adapter.FakeAdapter.code)

    def test_the_link_to_the_received_document_is_the_engines(self):
        record = self._receive(self._xml())
        clerk = self._user('inbound_clerk', ['account.group_account_manager'], company=self.tenant)
        bill = record.bill_id.with_user(clerk).with_context(allowed_company_ids=self.tenant.ids)
        with self.assertRaises(UserError):
            bill.write({'nc_inbound_id': False})
        for maker in (bill, bill.with_context(default_nc_inbound_id=record.id)):
            with self.assertRaises(UserError):
                maker.create({'move_type': 'in_invoice', 'partner_id': self.supplier.id,
                              **({'nc_inbound_id': record.id} if maker is bill else {})})
        bill.copy()

    def test_a_plain_user_cannot_reprocess_another_companys_document(self):
        self.supplier.write({'nc_trn': False})
        record = self._receive(self._xml())
        outsider = self._user('inbound_outsider2', ['ncollection_uae_einvoicing.group_einvoice_user'],
                              company=self.company)
        with self.assertRaises(AccessError):
            record.with_user(outsider).action_reprocess()


@tagged('post_install', '-at_install')
class TestInboundParser(InboundCase):

    def test_the_parser_reads_what_the_engine_wrote(self):
        facts = inbound_parse.parse(self._xml())
        self.assertEqual(facts['kind'], 'invoice')
        self.assertEqual(facts['type_code'], '380')
        self.assertEqual(facts['seller']['trn'], SELLER_TRN)
        self.assertEqual(facts['buyer']['trn'], BUYER_TRN)
        self.assertEqual(len(facts['lines']), 1)
        self.assertEqual(inbound_parse.check(facts), [])

    def test_an_amount_is_a_plain_decimal_or_nothing(self):
        for text, value in ((' 12.50 ', '12.50'), ('-3', '-3'), ('+3', '3'), ('.5', '0.5'), ('7.', '7')):
            node = etree.fromstring('<a><b>%s</b></a>' % text)
            self.assertEqual(inbound_parse._amount(node, 'b'), Decimal(value), text)
        for text in ('1E3', 'NaN', 'Infinity', '1_000', '1 000', '1,5', '\u0661\u0662', '--1', '.'):
            node = etree.fromstring('<a><b>%s</b></a>' % text)
            with self.assertRaises(inbound_parse.InboundError, msg=text):
                inbound_parse._amount(node, 'b')

    def test_a_credit_note_without_reference_is_refused(self):
        facts = inbound_parse.parse(self._xml())
        facts.update(kind='credit_note', billing_reference=None)
        self.assertIn('missing_reference', [code for code, _m in inbound_parse.check(facts)])

    def test_non_ubl_roots_are_refused(self):
        with self.assertRaises(inbound_parse.InboundError) as caught:
            inbound_parse.parse(b'<Order xmlns="urn:x"/>')
        self.assertEqual(caught.exception.code, 'not_ubl')
