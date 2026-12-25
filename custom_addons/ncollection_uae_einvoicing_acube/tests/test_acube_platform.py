# -*- coding: utf-8 -*-
"""One operator account for every company: what a tenant may touch is decided on the server, never in its database."""

import dataclasses
import json
import os
import tempfile
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.queue_job.exception import RetryableJobError
from odoo.addons.queue_job.tests.common import trap_jobs

from odoo.addons.ncollection_uae_einvoicing.tests.common import use_connection

from ..lib import acube
from .scripted_acube import ScriptedAcube, ubl
from .test_acube_adapter import OTHER_TIN, OWNER_TIN, STRANGER_TIN, TOKEN, AcubeCase, provider_of, webhook

entity = ScriptedAcube.entity_uuid


def bound(tin, *entities, uuid='uuid-a', company=1):
    return {'uuid': uuid, 'companies': {str(company): {'tin': tin, 'entities': list(entities or [entity(tin)])}}}


class PlatformFiles:

    def platform_files(self, bindings, account=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths = {}
        for name, data in (('account', account or {'email': 'operator@example.com', 'password': 'right-password'}),
                           ('bindings', bindings)):
            paths[name] = os.path.join(folder.name, name)
            with open(paths[name], 'w', encoding='utf-8') as handle:
                json.dump(data, handle)
        patcher = patch.dict(os.environ, {'NC_ACUBE_ACCOUNT_FILE_SANDBOX': paths['account'],
                                          'NC_ACUBE_BINDINGS_FILE_SANDBOX': paths['bindings']})
        patcher.start()
        self.addCleanup(patcher.stop)


@tagged('post_install', '-at_install')
class TestAcubePlatformAccount(PlatformFiles, AcubeCase):

    def setUp(self):
        super().setUp()
        acube._TOKENS.clear()
        acube._REGISTERED_TRN.clear()
        self.addCleanup(acube._TOKENS.clear)
        self.server = ScriptedAcube(OWNER_TIN, legal_entities=[OWNER_TIN, OTHER_TIN])
        self.server.linked = {OWNER_TIN, OTHER_TIN}  # the operator's login reaches both customers
        self.platform_files({'tenanta': bound(OWNER_TIN), 'tenantb': bound(OTHER_TIN, uuid='uuid-b')})
        self.adapter = self.platform(OWNER_TIN)

    def platform(self, tin, database='tenanta'):
        provider = provider_of(tin, database=database)
        provider.nc_acube_account = 'platform'

        def read(name):
            if name == 'webhook_token':
                return TOKEN
            raise AssertionError('the platform login must never be read from the tenant: %s' % name)
        return acube.AcubeAdapter(provider, read, transport=self.server)

    def refused(self, code, call):
        with self.assertRaises(contract.AdapterError) as caught:
            call()
        self.assertEqual((caught.exception.category, caught.exception.code),
                         (contract.ErrorCategory.CONFIGURATION, code))

    def test_each_company_sends_and_reads_only_its_own(self):
        sent = self.adapter.submit(self.make_request())
        self.assertEqual(sent.status, 'accepted', sent.error)
        self.assertTrue(self.adapter.fetch_status(sent.asp_document_id).events)
        other = self.platform(OTHER_TIN, 'tenantb')
        with self.assertRaises(contract.AdapterError) as caught:
            other.fetch_status(sent.asp_document_id)
        self.assertEqual(caught.exception.code, 'not-ours')

    def test_the_other_companys_mail_is_neither_listed_nor_fetched(self):
        xml = ubl('X-1', STRANGER_TIN, OTHER_TIN)
        theirs = 'invoices:' + self.server.receive('X-1', xml, OTHER_TIN, STRANGER_TIN)
        self.assertEqual(self.adapter.list_inbound()[0], [])
        with self.assertRaises(contract.AdapterError) as caught:
            self.adapter.fetch_inbound(theirs)
        self.assertEqual(caught.exception.code, 'not-ours')
        self.assertFalse([url for _method, url in self.server.calls if url.endswith('/source')])

    def test_typing_another_companys_tin_reaches_nothing(self):
        thief = self.platform(OTHER_TIN, 'tenanta')  # tenant A claims to be company B
        for call in (thief.list_inbound, thief.fetch_participant, lambda: thief.fetch_status('invoices:x')):
            self.refused('legal-entity-not-assigned', call)
        self.assertEqual(self.server.calls, [], 'not even a login')

    def test_a_document_without_its_legal_entity_is_not_trusted(self):
        sent = self.adapter.submit(self.make_request())
        self.server.documents[sent.asp_document_id.split(':')[1]]['legalEntityUuid'] = None
        with self.assertRaises(contract.AdapterError) as caught:
            self.adapter.fetch_status(sent.asp_document_id)
        self.assertEqual(caught.exception.code, 'not-ours')

    def test_the_uuid_and_the_tin_must_belong_together(self):
        self.platform_files({'tenanta': bound(OWNER_TIN, entity(OTHER_TIN))})
        result = self.adapter.submit(self.make_request())
        self.assertEqual((result.error.code, result.not_stored, self.server.posted),
                         ('legal-entity-mismatch', True, []))

    def with_trn(self, trn, role='Supplier', **kwargs):
        request = self.make_request(**kwargs)
        node = ('</cbc:EndpointID><cac:PartyTaxScheme><cbc:CompanyID>%s</cbc:CompanyID><cac:TaxScheme>'
                '<cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:PartyTaxScheme>' % trn).encode()
        head, sep, tail = request.xml.partition(b'<cac:Accounting%sParty>' % role.encode())
        return dataclasses.replace(request, xml=head + sep + tail.replace(b'</cbc:EndpointID>', node, 1))

    def test_a_document_cannot_name_another_vat_registration(self):
        for role, code in (('Supplier', '380'), ('Customer', '389')):
            result = self.adapter.submit(self.with_trn(OTHER_TIN + '00003', role, type_code=code, key_suffix=code))
            self.assertEqual((result.status, result.error.code, result.not_stored, self.server.posted),
                             ('rejected', 'trn-mismatch', True, []))
        self.assertEqual(self.adapter.submit(self.with_trn(OWNER_TIN + '00003')).status, 'accepted')

    def test_a_refused_login_never_refuses_the_document(self):
        odd = contract.AdapterError(contract.ErrorCategory.REJECTED, '422', 'the login answer was odd')
        with patch.object(acube.AcubeAdapter, '_find_existing', side_effect=odd):
            result = self.adapter.submit(self.make_request())
        self.assertEqual((result.status, result.not_stored), ('failed', True))

    def test_a_registration_corrected_at_acube_is_seen_at_once(self):
        with patch.dict(acube._REGISTERED_TRN, {('sandbox', entity(OWNER_TIN)): ('999', self.adapter.clock() + 999)}):
            self.assertEqual(self.adapter.submit(self.with_trn(OWNER_TIN + '00003')).status, 'accepted')

    def test_a_row_that_names_no_entity_is_not_opened(self):
        request = self.make_request()
        uuid = self.server.store('invoices', 'INV/2026/0001', request.xml, OWNER_TIN, OTHER_TIN)
        self.server.documents[uuid]['legalEntityUuid'] = None
        self.assertEqual((self.adapter.submit(request).status, self.server.posted), ('failed', []))
        self.assertFalse([url for _method, url in self.server.calls if url.endswith('/source')])

    def test_an_earlier_entity_of_the_same_company_stays_readable(self):
        sent = self.adapter.submit(self.make_request())
        self.server.documents[sent.asp_document_id.split(':')[1]]['legalEntityUuid'] = 'earlier-1'
        self.platform_files({'tenanta': bound(OWNER_TIN, entity(OWNER_TIN), 'earlier-1')})
        self.assertTrue(self.adapter.fetch_status(sent.asp_document_id).events)

    def test_a_server_without_the_account_calls_nothing(self):
        for damage in ({'NC_ACUBE_ACCOUNT_FILE_SANDBOX': '/nowhere'}, {'NC_ACUBE_BINDINGS_FILE_SANDBOX': '/nowhere'}):
            with patch.dict(os.environ, damage), self.assertRaises(contract.AdapterError) as caught:
                self.adapter.list_inbound()
            self.assertEqual(caught.exception.category, contract.ErrorCategory.CONFIGURATION)
        self.assertEqual(self.server.calls, [])

    def test_the_participant_is_this_company(self):
        found = self.adapter.fetch_participant()
        self.assertEqual((found['uuid'], found['tin'], found['status'], found['vat_trn'], found['capabilities']),
                         (entity(OWNER_TIN), OWNER_TIN, 'Active', OWNER_TIN + '00003',
                          ['billing.credit_note', 'billing.invoice']))

    def test_a_changed_legal_entity_is_a_trigger(self):
        def body(tin):
            return json.dumps({'eventId': 'e-9', 'eventType': 'legal_entity.synchronized', 'status': 'Active',
                               'legalEntityUuid': entity(tin), 'tin': tin}).encode()
        self.assertEqual(self.adapter.parse_callback({}, body(OTHER_TIN)), [], "another customer's")
        event, = self.adapter.parse_callback({}, body(OWNER_TIN))
        self.assertEqual((event.kind, event.status, event.asp_document_id), ('trigger', 'participant', None))
        self.assertNotIn(OWNER_TIN, repr(event))

    def test_events_without_an_id_are_told_apart_by_their_content(self):
        uuid = '01a0c453-5398-728c-8b10-84dd471cd797'
        ids = [self.adapter.parse_callback({}, json.dumps(
            {'eventType': 'invoice.outbound', 'status': status, 'invoiceUuid': uuid}).encode())[0].message_id
            for status in ('delivered', 'accepted', 'accepted')]
        self.assertEqual((len(set(ids)), ids[1]), (2, ids[2]))
        self.assertNotIn(uuid, ''.join(ids))

    def test_the_tax_data_document_is_handed_over_whole(self):
        sent = self.adapter.submit(self.make_request())
        self.assertEqual(self.adapter.fetch_status(sent.asp_document_id).artifacts, ())
        self.server.documents[sent.asp_document_id.split(':')[1]]['tdd'] = b'<TDD/>'
        self.assertEqual(self.adapter.fetch_status(sent.asp_document_id).artifacts, (('tdd', b'<TDD/>'),))


@tagged('post_install', '-at_install')
class TestAcubeProviderRecord(PlatformFiles, TransactionCase):

    def setUp(self):
        super().setUp()
        acube._TOKENS.clear()
        acube._REGISTERED_TRN.clear()
        self.addCleanup(acube._TOKENS.clear)
        self.company = self.env['res.company'].create({'name': 'Platform tenant'})
        self.company.partner_id.nc_tin = OWNER_TIN
        self.provider = self.env['ncollection.einvoice.provider'].create(
            {'name': 'A-Cube', 'company_id': self.company.id, 'adapter': 'acube'})
        self.server = ScriptedAcube(OWNER_TIN, legal_entities=[OWNER_TIN, OTHER_TIN])
        self.platform_files(self.binding())
        patcher = patch.object(type(self.env['ncollection.einvoice']), '_nc_adapter', lambda _self, provider: (
            acube.AcubeAdapter(provider, lambda name: TOKEN, transport=self.server)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manager = new_test_user(self.env, 'acube_manager', company_id=self.company.id,
                                     groups='base.group_user,ncollection_uae_einvoicing.group_einvoice_manager')
        self.reader = new_test_user(self.env, 'acube_reader', company_id=self.company.id,
                                    groups='base.group_user,ncollection_uae_einvoicing.group_einvoice_user')

    def binding(self):
        return {self.env.cr.dbname: bound(
            OWNER_TIN, company=self.company.id,
            uuid=self.env['ir.config_parameter'].sudo().get_param('database.uuid'))}

    def test_another_company_of_the_same_database_cannot_take_the_entity(self):
        thief = self.env['res.company'].create({'name': 'Second company'})
        thief.partner_id.nc_tin = OWNER_TIN  # types the TIN of the first one
        provider = self.env['ncollection.einvoice.provider'].create(
            {'name': 'A-Cube', 'company_id': thief.id, 'adapter': 'acube'})
        provider._nc_job_acube_check()
        self.assertEqual(provider.nc_acube_check, 'failed')
        self.assertIn('legal-entity-not-assigned', provider.nc_acube_check_error)
        self.assertEqual(self.server.calls, [])

    def test_a_new_database_with_the_name_of_a_deleted_one_gets_nothing(self):
        self.env['ir.config_parameter'].sudo().set_param('database.uuid', 'the-new-tenant')
        self.provider._nc_job_acube_check()
        self.assertIn('legal-entity-not-assigned', self.provider.nc_acube_check_error)
        self.assertEqual(self.server.calls, [])

    def test_the_check_shows_the_legal_entity(self):
        self.assertEqual(self.provider.nc_acube_account, 'platform')
        with trap_jobs() as trap:
            self.provider.with_user(self.manager).action_nc_acube_check()
            trap.assert_jobs_count(1)
        self.assertEqual(self.provider.nc_acube_check, 'queued')
        self.provider._nc_job_acube_check()
        self.assertEqual(
            (self.provider.nc_acube_check, self.provider.state, self.provider.nc_acube_entity_uuid,
             self.provider.nc_acube_entity_status, self.provider.asp_participant_id),
            ('ok', 'verified', entity(OWNER_TIN), 'Active', '0235:' + OWNER_TIN))
        self.server.entity_status = 'Inactive'
        self.provider._nc_job_acube_check()
        self.assertFalse(self.provider.asp_participant_id, 'an inactive company is not on the network')

    def test_a_failed_check_names_the_reason_and_no_secret(self):
        self.platform_files(self.binding(),
                            {'email': 'operator@example.com', 'password': 'wrong-one'})
        self.provider._nc_job_acube_check()
        self.assertEqual(self.provider.nc_acube_check, 'failed')
        self.assertIn('login-refused', self.provider.nc_acube_check_error)
        for secret in ('wrong-one', 'operator@example.com'):
            self.assertNotIn(secret, self.provider.nc_acube_check_error)

    def test_only_a_manager_checks_and_nobody_writes_the_result(self):
        with self.assertRaises(AccessError):
            self.provider.with_user(self.reader).action_nc_acube_check()
        with self.assertRaises(UserError):
            self.provider.with_user(self.manager).write({'nc_acube_entity_uuid': entity(OTHER_TIN)})
        with self.assertRaises(UserError):
            self.provider.with_user(self.manager).write({'nc_acube_check': 'ok'})

    def test_another_account_forgets_what_the_first_one_said(self):
        self.provider._nc_job_acube_check()
        self.provider.with_user(self.manager).write({'nc_acube_account': 'own'})
        self.assertFalse(self.provider.nc_acube_entity_uuid or self.provider.nc_acube_check)
        self.assertFalse(self.provider.asp_participant_id)
        self.assertEqual(self.provider.state, 'configured', 'no longer verified')

    def ingest(self, event_type, uuid, **extra):
        adapter = self.env['ncollection.einvoice']._nc_adapter(self.provider)
        with trap_jobs() as trap:
            self.env['ncollection.einvoice.event']._nc_ingest(
                self.provider, adapter.parse_callback({}, webhook(event_type, uuid, **extra)), 'callback')
            return trap

    def poll(self):
        switched_on = patch.object(type(self.env['ncollection.einvoice']), '_nc_switched_on', lambda *_args: True)
        with switched_on, trap_jobs() as trap:
            answer = self.env['ncollection.einvoice.inbound']._nc_job_poll(self.provider.id, True)
        return answer, trap

    def test_another_customers_webhook_leaves_no_trace(self):
        """The operator's account announces every customer's documents to every tenant: one that logged them would
        show its owner when, and how often, the others trade."""
        use_connection(self.provider)
        Log, uuid = self.env['ncollection.einvoice.webhook'], '01a0c453-5398-728c-8b10-84dd471cd797'
        for event_type in ('invoice.outbound', 'credit_note.outbound'):
            self.ingest(event_type, uuid, eventId='stranger-' + event_type).assert_jobs_count(0)
        for number in range(3):
            trap = self.ingest('invoice.inbound', uuid, eventId='in-%d' % number)
            trap.assert_jobs_count(1, only=self.env['ncollection.einvoice.inbound']._nc_job_poll)
            self.assertNotIn(uuid, str(trap.enqueued_jobs[0].args), 'the job names no document')
        self.server.receive('S-1', ubl('S-1', STRANGER_TIN, OTHER_TIN), OTHER_TIN, STRANGER_TIN)
        self.server.linked.add(OTHER_TIN)
        answer, trap = self.poll()
        self.assertEqual(answer, '0 listed', 'the list was really read')
        trap.assert_jobs_count(0)
        self.assertFalse(Log.search([('provider_id', '=', self.provider.id)]))

    def test_an_own_received_document_is_fetched_and_logged_once(self):
        use_connection(self.provider)
        Log, Inbound = self.env['ncollection.einvoice.webhook'], self.env['ncollection.einvoice.inbound']
        uuid = self.server.receive('S-2', ubl('S-2', STRANGER_TIN, OWNER_TIN), OWNER_TIN, STRANGER_TIN)
        self.ingest('invoice.inbound', uuid)
        for _twice in range(2):
            self.env.cr.execute('UPDATE ncollection_einvoice_poll_gate SET not_before = NULL')
            answer, trap = self.poll()
            self.assertEqual(answer, '1 listed')
            trap.assert_jobs_count(1, only=Inbound._nc_job_fetch)
        self.assertEqual(Log.search([('provider_id', '=', self.provider.id)]).mapped('event_type'), ['inbound'])

    def test_the_account_field_does_not_reopen_the_view_on_others(self):
        """The field is the Owner's to change; the operator's webhooks keep coming to the same address."""
        self.provider.with_user(self.manager).write({'nc_acube_account': 'own'})
        uuid, seen = '01a0c453-5398-728c-8b10-84dd471cd797', self.provider.read()
        self.ingest('invoice.outbound', uuid).assert_jobs_count(0)
        trap = self.ingest('invoice.inbound', uuid, eventId='e-2')
        self.assertNotIn(uuid, str([job.args for job in trap.enqueued_jobs]))
        body = json.dumps({'eventId': 'e-3', 'eventType': 'legal_entity.synchronized',
                           'legalEntityUuid': entity(OTHER_TIN)}).encode()
        self.assertEqual(self.env['ncollection.einvoice']._nc_adapter(self.provider).parse_callback({}, body), [])
        self.assertFalse(self.env['ncollection.einvoice.webhook'].search([('provider_id', '=', self.provider.id)]))
        self.assertEqual(self.provider.read(), seen)

    def trail(self):
        """Rows of the audit trail, where that module is installed."""
        return self.env['auditlog.log'].sudo().search_count([]) if 'auditlog.log' in self.env else 0

    def test_looking_for_nothing_changes_nothing_a_user_can_read(self):
        """When it looked is when ANOTHER customer received a document."""
        use_connection(self.provider)
        self.env.flush_all()
        self.env.cr.execute("UPDATE ncollection_einvoice_provider SET write_date = '2020-01-01' WHERE id = %s",
                            (self.provider.id,))
        self.provider.invalidate_recordset()
        seen, trail = self.provider.read(), self.trail()
        self.assertEqual(self.poll()[0], '0 listed')
        self.env.cr.execute('UPDATE ncollection_einvoice_poll_gate SET not_before = NULL')
        self.server.list_status, self.server.headers = 429, {'Retry-After': '600'}
        self.assertIn('poll failed', self.poll()[0])
        self.env.flush_all()
        self.provider.invalidate_recordset()
        self.assertEqual(self.provider.read(), seen)
        self.assertEqual(self.trail(), trail)
        with self.assertRaises(RetryableJobError) as caught:
            self.poll()
        self.assertGreater(caught.exception.seconds, 590, 'Retry-After holds for every webhook that follows')
        with self.assertRaises(AccessError):
            self.env['ncollection.einvoice.poll.gate'].with_user(self.manager).search_count([])

    def test_an_own_sent_document_is_logged_and_counted_once(self):
        """The rows an owner does see: an event of a document this company sent."""
        uuid = '01a0c453-5398-728c-8b10-84dd471cd797'
        submission = type(self.env['ncollection.einvoice.submission'])
        with patch.object(submission, 'search_count', lambda *_args, **_kwargs: 1):
            for _twice in range(2):
                self.ingest('invoice.outbound', uuid, eventId='same')
        log = self.env['ncollection.einvoice.webhook'].search([('provider_id', '=', self.provider.id)])
        self.assertEqual((len(log), log.delivery_count, log.event_type), (1, 2, 'invoice.outbound'))
        self.assertNotIn(uuid, str(log.read()))

    def test_the_webhook_log_is_the_managers_to_read_and_nobodys_to_write(self):
        Log = self.env['ncollection.einvoice.webhook']
        self.assertEqual(Log.with_user(self.manager).search_count([]), 0)
        with self.assertRaises(AccessError):
            Log.with_user(self.reader).search_count([])
        with self.assertRaises(UserError):  # the ORM's own refusal and ours are both one
            Log.with_user(self.manager).create({'provider_id': self.provider.id, 'message_id': 'forged'})


@tagged('post_install', '-at_install')
class TestAcubeTestEnvironment(TransactionCase):
    """A sandbox document is never issued: the screens say so, and never say it of a production one."""

    def test_only_the_sandbox_is_a_test_environment(self):
        company = self.env['res.company'].create({'name': 'Test environment company'})
        provider = self.env['ncollection.einvoice.provider'].create({
            'name': 'A-Cube', 'company_id': company.id, 'adapter': 'acube', 'nc_acube_environment': 'sandbox'})
        document = self.env['ncollection.einvoice'].new({'company_id': company.id})
        self.assertFalse(document.is_test_environment, 'a connection being prepared says nothing about a document')
        company.partner_id.nc_tin = OWNER_TIN
        use_connection(provider)
        document.invalidate_recordset(['is_test_environment'])
        inbound = self.env['ncollection.einvoice.inbound'].new(
            {'provider_id': provider.id, 'environment': provider._nc_environment()})
        self.assertTrue(document.is_test_environment)
        self.assertTrue(inbound.is_test_environment)
        with patch.object(type(provider), '_nc_environment', lambda record: 'acube:production'):
            document.invalidate_recordset(['is_test_environment'])
            self.assertFalse(document.is_test_environment)
            self.assertTrue(inbound.is_test_environment, 'it stays what it was when the provider changes')

    def test_a_company_without_a_provider_is_not_called_a_test(self):
        company = self.env['res.company'].create({'name': 'No provider company'})
        self.assertFalse(self.env['ncollection.einvoice'].new({'company_id': company.id}).is_test_environment)
