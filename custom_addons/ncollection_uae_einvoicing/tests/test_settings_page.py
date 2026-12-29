# -*- coding: utf-8 -*-
"""Settings > E-Invoicing, automatic sending and the printed copy."""

from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.queue_job.exception import RetryableJobError
from odoo.addons.queue_job.tests.common import trap_jobs

from ..models.print_electronic import TEMPLATE
from .common import GROUP, EInvoiceCase

MANAGER = 'account.group_account_manager,' + GROUP + 'group_einvoice_manager'


@tagged('post_install', '-at_install')
class TestSettingsPage(EInvoiceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls._user('einv.page.manager', MANAGER.split(','))
        cls.clerk = cls._user('einv.page.clerk', ['account.group_account_invoice', GROUP + 'group_einvoice_user'])
        cls.Config = cls.env['ncollection.einvoice.config']

    def _page(self, user):
        return self.Config.with_user(user).with_company(self.company)

    def _level(self, level):
        policy = type(self.env['ncollection.settings.policy'])
        genuine = policy._nc_level
        return patch.object(policy, '_nc_level', lambda rec, section, *a, **k: level if section == 'einvoicing'
                            else genuine(rec, section, *a, **k))

    def test_only_the_manager_group_reads_or_writes_it(self):
        with self._level('administer'):
            self.assertTrue(self._page(self.manager).nc_page_data()['editable'])
            for call in (lambda p: p.nc_page_data(), lambda p: p.nc_page_save({'auto_send': True}),
                         lambda p: p.nc_page_link('tax_map'), lambda p: p.nc_page_preview()):
                with self.assertRaises(AccessError):
                    call(self._page(self.clerk))
        self.assertFalse(self.config.auto_send)

    def test_the_section_level_decides(self):
        with self._level('view'):
            page = self._page(self.manager)
            self.assertFalse(page.nc_page_data()['editable'])
            with self.assertRaises(AccessError):
                page.nc_page_save({'auto_send': True})
        with self._level('hidden'), self.assertRaises(AccessError):
            self._page(self.manager).nc_page_data()

    def test_saves_the_listed_fields_and_nothing_else(self):
        with self._level('edit'):
            page = self._page(self.manager)
            data = page.nc_page_save({'auto_send': True, 'print_template': 'regular', 'alert_user_id': self.manager.id,
                                      'nc_legal_reg_authority': ' DED '})
            self.assertTrue(data['config']['auto_send'])
            self.assertEqual(data['details']['nc_legal_reg_authority'], 'DED')
            self.assertEqual(self.config.print_template, 'regular')
            self.assertEqual(self.company.partner_id.nc_legal_reg_authority, 'DED')
            for vals in ({'company_id': self.env.ref('base.main_company').id}, {'name': 'x'},
                         {'nc_link_state': 'active'}):
                with self.assertRaises(UserError):
                    page.nc_page_save(vals)

    def test_another_company_stays_out(self):
        other = self._company('EInv Other Co', tin='1777777777')
        stranger = self._user('einv.page.stranger', ['base.group_user'], company=other)
        with self._level('edit'):
            page = self._page(self.manager)
            with self.assertRaises(UserError):
                page.nc_page_save({'alert_user_id': stranger.id})
            page.nc_page_save({'email_pdf_copy': True})
            self.assertNotIn(stranger.id, [user[0] for user in page.nc_page_data()['users']])
        self.assertFalse(self.Config.sudo().search([('company_id', '=', other.id)]))

    def test_every_link_opens_and_an_unknown_one_does_not(self):
        with self._level('edit'):
            page = self._page(self.manager)
            for key in ('tax_map', 'payment_map', 'holidays', 'webhooks', 'monitoring', 'documents', 'providers',
                        'new_provider', 'advanced'):
                self.assertIn('type', page.nc_page_link(key), key)
            with self.assertRaises(UserError):
                page.nc_page_link('base.action_res_users')
            with self.assertRaises(UserError):      # nothing validated yet
                page.nc_page_preview()

    def test_the_page_never_shows_a_credential(self):
        self.env['ncollection.einvoice.provider'].sudo().create({'name': 'ASP', 'company_id': self.company.id})
        with self._level('edit'):
            card, = self._page(self.manager).nc_page_data()['providers']
        self.assertFalse([key for key in card
                          if any(word in key for word in ('secret', 'token', 'password', 'key', 'login'))])


@tagged('post_install', '-at_install')
class TestAutoSend(EInvoiceCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.clerk = cls._user('einv.auto.clerk', ['account.group_account_invoice', GROUP + 'group_einvoice_user'])

    def _posted(self):
        with trap_jobs() as trap:
            move = self._invoice()
        return move, trap

    def _steps(self, local_state='validated'):
        """The official validation answers ``local_state``; submitting is recorded, not done."""
        Record = type(self.env['ncollection.einvoice'])
        sent = []
        for name, step in (('action_validate', lambda rec: rec.sudo().write({'local_state': local_state})),
                           ('action_submit', lambda rec: sent.append(rec.move_id))):
            patcher = patch.object(Record, name, step)
            patcher.start()
            self.addCleanup(patcher.stop)
        return sent

    def test_off_by_default(self):
        _move, trap = self._posted()
        self.assertFalse([j for j in trap.enqueued_jobs if j.method_name == '_nc_job_auto_send'])

    def test_a_customer_invoice_is_queued_once_and_a_bill_never(self):
        self.config.auto_send = True
        move, trap = self._posted()
        self.assertEqual([j.recordset for j in trap.enqueued_jobs if j.method_name == '_nc_job_auto_send'], [move])
        with trap_jobs() as trap:
            self._invoice(move_type='in_invoice', lines=[
                {'name': 'Bill', 'price_unit': 5.0, 'tax_ids': [Command.clear()]}])
        self.assertFalse([j for j in trap.enqueued_jobs if j.method_name == '_nc_job_auto_send'])

    def test_the_whole_way(self):
        self.config.auto_send = True
        sent = self._steps()
        move, _trap = self._posted()
        self.assertEqual(move._nc_job_auto_send(), 'queued')
        self.assertEqual(sent, [move])

    def test_what_the_rules_refuse_is_not_sent_and_says_why(self):
        self.config.write({'auto_send': True, 'alert_user_id': self.clerk.id})
        sent = self._steps()
        self.buyer.write({'city': False, 'street': False})
        move, _trap = self._posted()
        self.assertEqual(move._nc_job_auto_send(), 'stopped')
        self.assertFalse(sent)
        self.assertTrue(move.activity_ids.filtered(lambda a: a.user_id == self.clerk))
        count = len(move.activity_ids)
        move._nc_job_auto_send()
        self.assertEqual(len(move.activity_ids), count, "one to-do, however often it is tried")

    def test_no_validator_waits_and_never_sends(self):
        self.config.auto_send = True
        sent = self._steps('locally_checked')
        move, _trap = self._posted()
        with self.assertRaises(RetryableJobError):
            move._nc_job_auto_send()
        self.assertFalse(sent)

    def test_switched_off_or_unposted_meanwhile(self):
        self.config.auto_send = True
        sent = self._steps()
        move, _trap = self._posted()
        self.config.auto_send = False
        self.assertEqual(move._nc_job_auto_send(), 'not wanted any more')
        self.config.auto_send = True
        move.button_draft()
        self.assertEqual(move._nc_job_auto_send(), 'not wanted any more')
        self.assertFalse(sent)

    def test_the_pdf_copy_goes_out_once_for_a_buyer_not_on_the_network(self):
        self.config.email_pdf_copy = True
        record = self._einvoice()
        with trap_jobs() as trap:
            record._transition('exchange_state', 'report_only', 'test')
            record._transition('exchange_state', 'report_only', 'test')
        copies = [j for j in trap.enqueued_jobs if j.method_name == '_nc_job_email_copy']
        self.assertEqual(len(copies), 0 if record.is_test_environment else 1)
        self.buyer.email = False
        self.assertEqual(record.move_id._nc_job_email_copy(), 'nothing to send')


@tagged('post_install', '-at_install')
class TestPrintedCopy(EInvoiceCase):

    def _ready(self):
        record = self._einvoice()
        record.action_prepare()
        record.action_generate_xml()
        return self._validated(record)

    def _html(self, move):
        return self.env['ir.actions.report']._render_qweb_html('account.report_invoice', move.ids)[0].decode()

    def test_the_electronic_copy_prints_the_prepared_document(self):
        record = self._ready()
        move = record.move_id
        self.assertEqual(move._get_name_invoice_report(), TEMPLATE)
        html = self._html(move)
        for text in ('Electronic Tax Invoice', move.name, '198765432102003', '134567890123003', '210.00'):
            self.assertIn(text, html)
        self.config.print_check_code = True
        self.assertTrue(move._nc_electronic_print()['qr'].startswith('data:image/png'))

    def test_the_regular_invoice_prints_otherwise(self):
        record = self._ready()
        move = record.move_id
        self.config.print_template = 'regular'
        self.assertNotEqual(move._get_name_invoice_report(), TEMPLATE)
        self.config.write({'print_template': 'electronic', 'enabled': False})
        self.assertNotEqual(move._get_name_invoice_report(), TEMPLATE)
        self.config.enabled = True
        self.assertEqual(move._get_name_invoice_report(), TEMPLATE)
        record.sudo().write({'local_state': 'validation_failed'})
        self.assertNotEqual(move._get_name_invoice_report(), TEMPLATE)

    def test_an_invoice_without_e_invoice_prints_as_before(self):
        self.assertNotEqual(self._invoice()._get_name_invoice_report(), TEMPLATE)
