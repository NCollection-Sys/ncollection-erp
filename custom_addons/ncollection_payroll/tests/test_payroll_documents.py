# -*- coding: utf-8 -*-
"""Payroll phase 3 (synthetic data): the printed payslip, e-mail, the merged salary entry."""
from datetime import date
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import PayrollCase

OCT = (date(2026, 10, 1), date(2026, 10, 31))


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollDocuments(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.payable = cls.env['account.account'].create({
            'name': 'Salaries payable D', 'code': 'TSALPD', 'account_type': 'liability_payable', 'reconcile': True})
        cls.env.ref('ncollection_payroll.rule_net').account_credit = cls.payable

    def _batch(self):
        run = self.env['hr.payslip.run'].create({'name': 'Batch D', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slips = self._slip(self.employee, run=run) | self._slip(self.employee_b, run=run)
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        return run, slips

    def _html(self, slip, **layout):
        return self.env['ir.actions.report'].with_context(nc_payslip_layout=layout)._render_qweb_html(
            'payroll.action_report_payslip', slip.ids)[0].decode()

    # ------------------------------------------------------------------ the printed payslip
    def test_d01_sections_follow_the_layout(self):
        self._slip(self.employee, OCT).action_payslip_done()
        slip = self._slip()
        plain = self._html(slip, nc_slip_ytd=False, nc_slip_days=False, nc_slip_signature=False)
        self.assertIn('12,600.00', plain)
        self.assertNotIn('25,200.00', plain)
        self.assertNotIn('168.00', plain)
        full = self._html(slip, nc_slip_ytd=True, nc_slip_days=True, nc_slip_style='boxed', nc_slip_note='Private <b>')
        self.assertIn('25,200.00', full, 'October and November')
        self.assertIn('168.00', full)
        self.assertIn('nc-slip-boxed', full)
        self.assertIn('Private &lt;b&gt;', full, 'the note is text, never HTML')
        self.assertEqual(slip._nc_year_totals(11)['NET'], 12600.0, 'the year of the company starts in November')

    def test_d02_layout_screen(self):
        slip = self._slip()
        Layout = self.env['ncollection.payroll.payslip.layout']
        with self.assertRaises(AccessError):
            Layout.with_user(self.payroll_user).create({})
        wizard = Layout.with_user(self.payroll_manager).create({'nc_slip_style': 'striped', 'nc_slip_ytd': True})
        self.assertTrue(wizard.has_payslip)
        self.assertIn('nc-slip-striped', wizard.preview)
        self.assertEqual(self.company.nc_slip_style, 'document', 'a preview saves nothing')
        wizard.action_save()
        self.assertEqual((self.company.nc_slip_style, self.company.nc_slip_ytd), ('striped', True))
        self.assertIn('nc-slip-striped', self._html(slip))

    def test_d03_payroll_journal(self):
        run = self.env['hr.payslip.run'].create({'name': 'Journal D', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        self._slip(self.employee, run=run)
        self._slip(self.employee_b, run=run)
        table = run._nc_journal_table()
        net = [code for code, _name in table['columns']].index('NET')
        self.assertEqual(len(table['rows']), 2)
        self.assertEqual(table['totals'][net], 18600.0)
        html = self.env['ir.actions.report']._render_qweb_html(
            'ncollection_payroll.action_report_payroll_journal', run.ids)[0]
        self.assertIn(b'18,600.00', html)

    # ------------------------------------------------------------------ e-mail
    def _send(self):
        pdf = patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf',
                           lambda *a, **k: (b'%PDF-1.4', 'pdf'))
        with pdf, patch.object(type(self.env['ir.cron']), '_commit_progress', lambda *a, **k: 60):
            self.env['hr.payslip']._cron_nc_send_payslips()

    def test_d04_payslip_goes_to_its_employee_only(self):
        self.employee.write({'work_email': 'a.work@example.com', 'private_email': 'a.home@example.com'})
        self.employee_b.write({'work_email': False, 'private_email': False})
        self.employee_b.work_contact_id.email = False
        self.company.write({'nc_payslip_send': 'confirmed', 'nc_payslip_send_to': 'private'})
        _run, slips = self._batch()
        by_employee = {slip.employee_id: slip for slip in slips}
        slip_a, slip_b = by_employee[self.employee], by_employee[self.employee_b]
        self.assertEqual((slip_a.nc_send_state, slip_b.nc_send_state), ('queued', 'no_address'))
        before = self.env['mail.mail'].search([], order='id desc', limit=1).id
        self._send()
        mails = self.env['mail.mail'].search([('id', '>', before or 0), ('model', '=', 'hr.payslip')])
        self.assertEqual(mails.mapped('email_to'), ['a.home@example.com'])
        self.assertFalse(mails.recipient_ids | mails.partner_ids)
        self.assertFalse(mails.email_cc)
        self.assertEqual(len(mails.attachment_ids), 1)
        self.assertNotIn('12,600', mails.body_html, 'no figure in the message itself')
        self.assertEqual(slip_a.nc_send_state, 'sent')
        self._send()
        self.assertEqual(self.env['mail.mail'].search_count([('id', '>', before or 0), ('model', '=', 'hr.payslip')]),
                         1, 'sent once')

    def test_d05_sent_when_paid_or_on_demand(self):
        self.employee.work_email = 'a.work@example.com'
        draft = self._slip(self.employee_b)
        draft.with_user(self.payroll_manager).action_nc_send()
        self.assertFalse(draft.nc_send_state, 'only a confirmed payslip is sent')
        with self.assertRaises(AccessError):
            draft.with_user(self.plain).action_nc_send()
        old = self._slip(self.employee, OCT)
        old.action_payslip_done()
        self.company.nc_payslip_send = 'paid'
        slip = self._slip()
        slip.action_payslip_done()
        self.assertEqual((old.nc_send_state, slip.nc_send_state), (False, 'on_payment'))
        self._send()
        self.assertEqual(slip.nc_send_state, 'on_payment')
        line = slip._nc_salary_payable_lines()
        bank = self.env['account.journal'].search(
            [('type', '=', 'bank'), ('company_id', '=', self.company.id)], limit=1) \
            or self.env['account.journal'].create({'name': 'Bank D', 'code': 'TBKD', 'type': 'bank'})
        self.env['account.payment.register'].with_context(
            active_model='account.move.line', active_ids=line.ids).create(
            {'journal_id': bank.id}).action_create_payments()
        self.assertEqual(slip.nc_payment_state, 'paid')
        self._send()
        self.assertEqual((old.nc_send_state, slip.nc_send_state), (False, 'sent'))
        slip.with_user(self.payroll_user).action_nc_send()
        self.assertEqual(slip.nc_send_state, 'queued', 'sent again on demand')

    # ------------------------------------------------------------------ one entry for the batch
    def test_d06_merged_entry(self):
        self.company.nc_merged_entry = True
        run, slips = self._batch()
        move = slips.move_id
        self.assertEqual((len(move), move.state), (1, 'posted'))
        self.assertFalse(move.line_ids.partner_id)
        text = ' '.join([move.ref or '', str(move.narration or '')] + move.line_ids.mapped('name'))
        for employee in self.employee | self.employee_b:
            self.assertNotIn(employee.name, text)
        owed = move.line_ids.filtered(lambda ln: ln.account_id == self.payable)
        self.assertEqual(sum(owed.mapped('credit')), 18600.0)
        self.assertAlmostEqual(sum(move.line_ids.mapped('balance')), 0.0, 2)
        self.assertEqual(set(slips.mapped('nc_payment_state')), {'not_paid'})
        self.assertEqual(sum(slip._nc_open_salary() for slip in slips), 18600.0)
        manager = slips.with_user(self.payroll_manager)
        with self.assertRaises(UserError):
            manager[0].action_nc_register_payment()
        with self.assertRaises(UserError):
            manager[0].action_payslip_cancel()
        with self.assertRaises(AccessError):
            manager[0].write({'nc_merged': False})
        action = run.with_user(self.payroll_manager).action_nc_register_payment()
        bank = self.env['account.journal'].create({'name': 'Bank E', 'code': 'TBKE', 'type': 'bank'})
        self.env['account.payment.register'].with_context(**action['context']).create(
            {'journal_id': bank.id}).action_create_payments()
        self.assertEqual(run.nc_payment_state, 'paid')

    def test_d07_merged_entry_is_cancelled_with_the_batch(self):
        self.company.nc_merged_entry = True
        run, slips = self._batch()
        move = slips.move_id
        with self.assertRaises(AccessError):
            run.with_user(self.payroll_user).action_nc_cancel_payslips()
        run.with_user(self.payroll_manager).action_nc_cancel_payslips()
        self.assertEqual(set(slips.mapped('state')), {'cancel'})
        self.assertFalse(slips.move_id)
        self.assertEqual(len(slips.nc_reversal_move_id), 1, 'one reversal for the one entry')
        self.assertAlmostEqual(sum((move | slips.nc_reversal_move_id).line_ids.filtered(
            lambda ln: ln.account_id == self.payable).mapped('balance')), 0.0, 2)

    def test_d08_a_client_cannot_ask_for_a_draft_entry(self):
        slip = self._slip()
        slip.with_context(nc_payroll_merge=True).action_payslip_done()
        self.assertEqual(slip.move_id.state, 'posted')

    # ------------------------------------------------------------------ the design of every other document
    def test_d09_prints_in_the_design_of_the_system(self):
        slip = self._slip()
        self.company.external_report_layout_id = self.env.ref('ncollection_branding.external_layout_nc')
        html = self._html(slip)
        for expected in ('o_report_layout_nc', 'NC Document', 'class="o_nc_table"', 'o_nc_signatures'):
            self.assertIn(expected, html)
        self.assertNotIn('o_main_table"', html)
        for key in ('external_layout_standard', 'external_layout_boxed', 'external_layout_bubble'):
            self.company.external_report_layout_id = self.env.ref('web.' + key)
            html = self._html(slip)
            self.assertIn('o_nc_table table o_main_table', html, 'the layout draws the tables as invoice lines')
            self.assertNotIn('o_report_layout_nc', html.split('</style>')[-1])

    def test_d10_print_settings(self):
        """The payslip has its own row: a payroll manager changes it, an officer does not."""
        slip = self._slip()
        kind = self.env.ref('ncollection_payroll.doc_type_payslip')
        self.company.external_report_layout_id = self.env.ref('ncollection_branding.external_layout_nc')
        self.assertFalse(kind.nc_show_stamp, 'a salary document is stamped only when somebody asks for it')
        with self.assertRaises(AccessError):
            kind.with_user(self.payroll_user).write({'nc_title': 'X'})
        kind.with_user(self.payroll_manager).write({'nc_title': 'Salary slip', 'nc_primary_color': '#0A7B5C'})
        html = self._html(slip)
        self.assertIn('Salary slip', html)
        self.assertIn('#0A7B5C', html)

    def test_d11_language_and_direction(self):
        self.env['res.lang']._activate_lang('ar_001')
        slip = self._slip()
        self.assertFalse(slip._nc_print_rtl())
        self.employee.lang = 'ar_001'
        self.assertEqual(slip._nc_print_lang(), 'ar_001', 'the language of the employee')
        kind = self.env.ref('ncollection_payroll.doc_type_payslip')
        kind.nc_print_lang = 'en_US'
        self.assertEqual(slip._nc_print_lang(), 'en_US', 'unless Print Settings fix one')
        kind.nc_direction = 'rtl'
        self.assertTrue(slip._nc_print_rtl())

    def test_d12_file_name_and_details(self):
        slip = self._slip()
        self.employee.name = 'A/B: C'
        self.assertEqual(slip._nc_print_filename(), 'Payslip - A-B- C - 11-2026')
        labels = [row[0] for row in slip._nc_print_details()]
        self.assertIn('Period', labels)
        self.assertNotIn('Department', labels, 'what is not known is left out')
        action = slip.with_user(self.payroll_user).action_nc_print()
        self.assertEqual(action['report_name'], 'ncollection_payroll.report_payslip')
