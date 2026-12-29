# -*- coding: utf-8 -*-
from datetime import date
from unittest.mock import patch

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..models.deferral import deferral_shares


@tagged('post_install', '-at_install')
class TestClosing(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        Account = cls.env['account.account']
        cls.prepaid = Account.create({'name': 'Prepaid t', 'code': 'CL101', 'account_type': 'asset_prepayments'})
        cls.deferred = Account.create({'name': 'Deferred t', 'code': 'CL201', 'account_type': 'liability_current'})
        cls.long = Account.create({'name': 'Loan long t', 'code': 'CL202', 'account_type': 'liability_non_current'})
        cls.short = Account.create({'name': 'Loan short t', 'code': 'CL203', 'account_type': 'liability_current'})
        cls.interest = Account.create({'name': 'Interest t', 'code': 'CL601', 'account_type': 'expense'})
        cls.misc = cls.company_data['default_journal_misc']
        cls.company.write({
            'nc_deferred_expense_account_id': cls.prepaid.id, 'nc_deferred_revenue_account_id': cls.deferred.id,
            'nc_deferred_journal_id': cls.misc.id, 'nc_deferred_method': 'month'})
        cls.clerk = new_test_user(cls.env, 'nc_cl_clerk', groups='base.group_user,account.group_account_invoice')
        cls.accountant = new_test_user(cls.env, 'nc_cl_acc', groups='base.group_user,account.group_account_user')
        cls.manager = new_test_user(cls.env, 'nc_cl_mgr', groups='base.group_user,account.group_account_manager')

    def _doc(self, move_type, amount, start=None, end=None, day=date(2026, 1, 10), tax=None, due=None, post=True):
        move = self.env['account.move'].create({
            'move_type': move_type, 'partner_id': self.partner_a.id, 'invoice_date': day, 'date': day,
            'invoice_date_due': due or day, 'invoice_payment_term_id': False,
            'invoice_line_ids': [Command.create({
                'name': 'Rent', 'quantity': 1, 'price_unit': amount, 'tax_ids': [Command.set(tax.ids if tax else [])],
                'nc_deferred_start_date': start, 'nc_deferred_end_date': end})]})
        if post:
            move.action_post()
        return move

    # ------------------------------------------------------------ deferrals
    def test_shares_add_up_to_the_cent_with_every_method(self):
        rounding = self.company.currency_id.round
        for method in ('day', 'month', 'full_months'):
            shares = deferral_shares(1000.0, date(2026, 1, 15), date(2026, 7, 14), method, rounding)
            self.assertEqual(len(shares), 7)
            self.assertAlmostEqual(sum(a for _d, a in shares), 1000.0, places=6)
            self.assertEqual(shares[0][0], date(2026, 1, 31))
        year = deferral_shares(1200, date(2026, 1, 1), date(2026, 12, 31), 'month', rounding)
        self.assertEqual({a for _d, a in year}, {100.0})

    @freeze_time('2026-04-15')
    def test_a_yearly_bill_becomes_twelve_months(self):
        bill = self._doc('in_invoice', 1200.0, date(2026, 1, 1), date(2026, 12, 31))
        expense = bill.invoice_line_ids.account_id
        entries = bill.nc_deferral_ids
        self.assertEqual(len(entries), 13)
        self.assertEqual(len(entries.filtered(lambda m: m.state == 'posted')), 4, 'the document and January to March')
        self.assertTrue(all(m.auto_post == 'at_date' for m in entries if m.state == 'draft'))
        booked = self.env['account.move.line'].search([
            ('move_id', 'in', (bill + entries).ids), ('parent_state', '=', 'posted')])
        self.assertAlmostEqual(sum(booked.filtered(lambda li: li.account_id == expense).mapped('balance')), 300.0)
        self.assertAlmostEqual(sum(booked.filtered(lambda li: li.account_id == self.prepaid).mapped('balance')), 900.0)

    @freeze_time('2026-04-15')
    def test_an_invoice_defers_revenue_and_a_draft_reset_takes_it_all_back(self):
        invoice = self._doc('out_invoice', 600.0, date(2026, 1, 1), date(2026, 6, 30))
        self.assertEqual(len(invoice.nc_deferral_ids), 7)
        entries = invoice.nc_deferral_ids
        invoice.button_draft()
        self.assertFalse(invoice.nc_deferral_ids)
        left = self.env['account.move.line'].search([
            ('move_id', 'in', entries.exists().ids), ('parent_state', '=', 'posted'),
            ('account_id', '=', self.deferred.id)])
        self.assertAlmostEqual(sum(left.mapped('balance')), 0.0)
        invoice.action_post()
        self.assertEqual(len(invoice.nc_deferral_ids), 7, 'posting again spreads it again, once')

    def test_a_period_inside_the_month_of_the_document_needs_no_entries(self):
        self.assertFalse(self._doc('in_invoice', 100.0, date(2026, 1, 1), date(2026, 1, 31)).nc_deferral_ids)
        self.assertFalse(self._doc('in_invoice', 100.0).nc_deferral_ids)

    def test_dates_must_make_sense_and_the_accounts_must_be_set(self):
        with self.assertRaises(ValidationError):
            self._doc('in_invoice', 100.0, date(2026, 5, 1), date(2026, 4, 1), post=False)
        with self.assertRaises(ValidationError):
            self._doc('in_invoice', 100.0, date(2026, 5, 1), None, post=False)
        self.company.nc_deferred_journal_id = False
        with self.assertRaises(UserError):
            self._doc('in_invoice', 100.0, date(2026, 1, 1), date(2026, 12, 31))

    @freeze_time('2026-04-15')
    def test_the_deferred_report_agrees_with_the_ledger(self):
        self._doc('in_invoice', 1200.0, date(2026, 1, 1), date(2026, 12, 31))
        report = self.env['ncollection.account.report.def.expense'].with_user(self.accountant).create(
            {'date_from': date(2026, 2, 1), 'date_to': date(2026, 3, 31)})
        total = report._nc_compute_lines()[-1]
        self.assertAlmostEqual(total['debit'], 1200.0)
        self.assertAlmostEqual(total['opening_balance'], 100.0)
        self.assertAlmostEqual(total['balance'], 200.0)
        self.assertAlmostEqual(total['closing_balance'], 900.0)
        waiting = sum(self.env['account.move.line'].search([
            ('account_id', '=', self.prepaid.id), ('parent_state', '=', 'posted'),
            ('date', '<=', date(2026, 3, 31))]).mapped('balance'))
        self.assertAlmostEqual(total['closing_balance'], waiting)

    # ------------------------------------------------------------ loans
    def _loan(self, **vals):
        return self.env['ncollection.loan'].with_user(self.accountant).create(dict({
            'name': 'Van', 'amount': 12000.0, 'rate': 6.0, 'duration': 12, 'date_start': date(2026, 1, 1),
            'journal_id': self.misc.id, 'long_term_account_id': self.long.id, 'short_term_account_id': self.short.id,
            'expense_account_id': self.interest.id}, **vals))

    def test_the_plan_repays_exactly_what_was_borrowed(self):
        for method in ('annuity', 'principal', 'bullet'):
            for rate in (0.0, 6.0):
                loan = self._loan(method=method, rate=rate)
                loan.action_compute()
                self.assertEqual(len(loan.line_ids), 12)
                self.assertAlmostEqual(sum(loan.line_ids.mapped('principal')), 12000.0, places=2)
                self.assertAlmostEqual(loan.line_ids[-1].balance, 0.0, places=2)
        loan = self._loan()
        loan.action_compute()
        self.assertAlmostEqual(loan.line_ids[0].interest, 60.0)
        self.assertAlmostEqual(loan.line_ids[0].payment, 1032.80, places=2)

    @freeze_time('2026-04-15')
    def test_confirming_books_the_instalments_and_freezes_the_plan(self):
        loan = self._loan(method='principal')
        loan.action_compute()
        loan.action_confirm()
        self.assertEqual(len(loan.move_ids), 12)
        self.assertEqual(len(loan.move_ids.filtered(lambda m: m.state == 'posted')), 3)
        self.assertAlmostEqual(loan.outstanding, 9000.0)
        with self.assertRaises(UserError):
            loan.line_ids[0].principal = 1.0
        with self.assertRaises(UserError):
            loan.unlink()
        loan.action_current_portion()
        at_month_end = self.env['account.move.line'].search([
            ('move_id', 'in', loan.move_ids.ids), ('account_id', '=', self.long.id), ('date', '=', date(2026, 3, 31)),
            ('parent_state', '=', 'posted')])
        # February and March are booked; the ten instalments after 31 March all fall due within the year
        self.assertAlmostEqual(sum(at_month_end.mapped('balance')), 10000.0)
        with self.assertRaises(UserError):
            loan.action_current_portion()
        with self.assertRaises(AccessError):
            loan.write({'state': 'draft'})
        loan.action_draft()
        self.assertEqual(loan.state, 'draft')

    # ------------------------------------------------------------ fiscal years
    def test_a_long_first_year_is_followed_and_its_neighbours_give_way(self):
        self.env['ncollection.fiscal.year'].create({
            'name': 'First', 'date_from': date(2025, 10, 1), 'date_to': date(2026, 12, 31)})
        dates = self.company.compute_fiscalyear_dates(date(2026, 5, 1))
        self.assertEqual((dates['date_from'], dates['date_to']), (date(2025, 10, 1), date(2026, 12, 31)))
        dates = self.company.compute_fiscalyear_dates(date(2025, 5, 1))
        self.assertEqual((dates['date_from'], dates['date_to']), (date(2025, 1, 1), date(2025, 9, 30)))
        with self.assertRaises(ValidationError):
            self.env['ncollection.fiscal.year'].create({
                'name': 'Overlap', 'date_from': date(2026, 12, 1), 'date_to': date(2027, 12, 31)})

    # ------------------------------------------------------------ lock dates
    def test_lock_dates_are_odoos_own_and_for_the_accounting_administrator(self):
        with self.assertRaises(AccessError):
            self.env['ncollection.lock.dates'].with_user(self.accountant).create({})
        Wizard = self.env['ncollection.lock.dates'].with_user(self.manager)
        wizard = Wizard.create({'sale_lock_date': date(2026, 1, 31)})
        wizard.action_save()
        self.assertEqual(self.company.sale_lock_date, date(2026, 1, 31))
        invoice = self._doc('out_invoice', 10.0, day=date(2026, 1, 10))
        self.assertGreater(invoice.date, date(2026, 1, 31), 'a locked day is not used')
        wizard = Wizard.create({'hard_lock_date': date(2025, 12, 31)})
        with self.assertRaises(UserError):
            wizard.action_save()
        self.assertFalse(self.company.hard_lock_date)

    def test_an_exception_opens_a_period_and_ends(self):
        self.company.fiscalyear_lock_date = date(2026, 1, 31)
        wizard = self.env['ncollection.lock.dates'].with_user(self.manager).create({
            'exception_field': 'fiscalyear_lock_date', 'exception_reason': 'Late bill',
            'exception_user_id': self.accountant.id})
        wizard.action_add_exception()
        company = self.company.with_user(self.accountant)
        self.assertEqual(company.user_fiscalyear_lock_date, date.min)
        self.env['ncollection.lock.dates'].with_user(self.manager).create({}).action_revoke_exceptions()
        self.env.invalidate_all()
        self.assertEqual(company.user_fiscalyear_lock_date, date(2026, 1, 31))

    # ------------------------------------------------------------ tax returns
    def test_a_tax_return_freezes_locks_and_can_be_reopened(self):
        sale, purchase = self.company_data['default_tax_sale'], self.company_data['default_tax_purchase']
        group = (sale + purchase).tax_group_id
        group.write({'tax_payable_account_id': self.short.id, 'tax_receivable_account_id': self.prepaid.id})
        self._doc('out_invoice', 1000.0, tax=sale)
        self._doc('in_invoice', 400.0, tax=purchase)
        out, inp = 1000.0 * sale.amount / 100, 400.0 * purchase.amount / 100
        ret = self.env['ncollection.tax.return'].with_user(self.accountant).create(
            {'date_from': date(2026, 1, 1), 'date_to': date(2026, 3, 31)})
        self.assertAlmostEqual(ret.tax_output, out)
        self.assertAlmostEqual(ret.tax_input, inp)
        self.assertAlmostEqual(ret.tax_net, out - inp)
        self.assertEqual(ret.date_deadline, date(2026, 4, 28))
        ret.action_review()
        with self.assertRaises(AccessError):
            ret.action_submit()
        with self.assertRaises(AccessError):
            ret.write({'state': 'paid'})
        with self.assertRaises(AccessError):
            ret.with_context(nc_tax_return_step=True).write({'state': 'paid'})
        reader = new_test_user(self.env, 'closing_reader', groups='account.group_account_readonly')
        with self.assertRaises(AccessError):
            ret.with_user(reader).action_refresh()
        with self.assertRaises(AccessError):
            ret.with_user(reader)._step({'state': 'paid'})
        self.assertEqual(ret.state, 'reviewed')
        draft = self._doc('out_invoice', 5.0, tax=sale, post=False)
        with self.assertRaises(UserError):
            ret.with_user(self.manager).action_submit()
        draft.unlink()
        ret.with_user(self.manager).action_submit()
        self.assertEqual(self.company.tax_lock_date, date(2026, 3, 31))
        closing = ret.move_id.line_ids.filtered(lambda li: li.account_id in (self.short + self.prepaid))
        self.assertAlmostEqual(-sum(closing.mapped('balance')), out - inp)
        with self.assertRaises(UserError):
            ret.action_refresh()
        with self.assertRaises(UserError):
            ret.unlink()
        ret.with_user(self.manager).action_reopen()
        self.assertFalse(self.company.tax_lock_date)
        self.assertEqual(ret.state, 'draft')
        with self.assertRaises(ValidationError):
            ret.copy()

    # ------------------------------------------------------------ working files
    def test_a_working_file_shows_what_changed_after_the_review(self):
        self._doc('out_invoice', 100.0, day=date(2026, 2, 1))
        file = self.env['ncollection.working.file'].with_user(self.accountant).create(
            {'date_from': date(2026, 1, 1), 'date_to': date(2026, 12, 31)})
        self.assertAlmostEqual(sum(file.line_ids.mapped('balance')), 0.0, msg='a trial balance adds up')
        with self.assertRaises(UserError):
            file.action_close()
        file.line_ids.action_review()
        self.assertEqual(file.progress, 100.0)
        self._doc('out_invoice', 50.0, day=date(2026, 2, 2))
        file.action_refresh()
        self.assertGreater(file.changed_count, 0)
        file.line_ids.action_review()
        file.action_close()
        with self.assertRaises(UserError):
            file.line_ids[0].note = 'late'

    # ------------------------------------------------------------ reminders
    def test_reminders_go_up_one_level_at_a_time(self):
        self.partner_a.email = 'customer@example.com'
        Level = self.env['ncollection.followup.level']
        self.assertEqual(Level.search([('company_id', '=', self.company.id)]).mapped('delay'), [15, 30, 45])
        self._doc('out_invoice', 100.0, day=date(2026, 1, 1), due=date(2026, 1, 1))
        with freeze_time('2026-01-10'):
            self.env.invalidate_all()
            self.assertAlmostEqual(self.partner_a.nc_overdue, 100.0)
            self.assertFalse(self.partner_a.nc_followup_next_id)
        with freeze_time('2026-03-01'):
            self.env.invalidate_all()
            partner = self.partner_a.with_user(self.clerk)
            self.assertEqual(partner.nc_followup_next_id.delay, 15, 'the first reminder comes first, however late')
            partner.action_nc_send_reminder()
            sent = self.env['mail.message'].sudo().search([
                ('model', '=', 'res.partner'), ('res_id', '=', self.partner_a.id),
                ('message_type', '=', 'user_notification')], limit=1)
            self.assertIn('table', sent.body)
            self.assertEqual(sent.notified_partner_ids, self.partner_a)
            self.assertNotIn('table', ''.join(self.partner_a.message_ids.mapped('body')), 'no figures in the history')
            self.assertEqual(self.partner_a.nc_followup_level_id.delay, 15)
            sent, skipped = self.partner_a._nc_send_reminders(force=True)
            self.assertEqual((sent, len(skipped)), (0, 1), 'never twice on one day')
        with freeze_time('2026-03-10'):
            self.env.invalidate_all()
            self.assertFalse(self.partner_a.nc_followup_next_id, 'fifteen days between the first and the second')
        with freeze_time('2026-03-20'):
            self.env.invalidate_all()
            self.assertEqual(self.partner_a.nc_followup_next_id.delay, 30)

    def test_nothing_is_sent_by_itself_unless_it_is_switched_on(self):
        self.partner_a.email = 'customer@example.com'
        self._doc('out_invoice', 100.0, day=date(2026, 1, 1), due=date(2026, 1, 1))
        Partner = type(self.env['res.partner'])
        Reminders = self.env['res.partner'].sudo()       # the job runs as the system
        with freeze_time('2026-03-01'), patch.object(Partner, '_nc_send_reminder', autospec=True) as send, \
                patch.object(type(self.env['ir.cron']), '_commit_progress'):
            self.env.invalidate_all()
            Reminders._cron_nc_payment_reminders()
            send.assert_not_called()
            self.company.nc_followup_auto = True
            self.partner_a.nc_followup_excluded = True
            Reminders._cron_nc_payment_reminders()
            send.assert_not_called()
            self.partner_a.nc_followup_excluded = False
            Reminders._cron_nc_payment_reminders()
            send.assert_called_once()

    # ------------------------------------------------------------ journal audit
    def test_the_journal_audit_balances(self):
        self._doc('out_invoice', 100.0)
        report = self.env['ncollection.account.report.journal.audit'].with_user(self.accountant).create(
            {'date_from': date(2026, 1, 1), 'date_to': date(2026, 12, 31)})
        total = report._nc_compute_lines()[-1]
        self.assertAlmostEqual(total['debit'], total['credit'])
        self.assertGreater(total['debit'], 0)

    def test_another_company_sees_nothing_of_it(self):
        loan = self._loan()
        other = self.env['res.company'].create({'name': 'Other'})
        self.assertEqual(self.env['ncollection.followup.level'].search_count([('company_id', '=', other.id)]), 3)
        user = new_test_user(self.env, 'nc_cl_other', groups='base.group_user,account.group_account_user',
                             company_id=other.id, company_ids=[Command.set(other.ids)])
        self.assertFalse(self.env['ncollection.loan'].with_user(user).search([('id', '=', loan.id)]))
        with self.assertRaises(AccessError):
            loan.with_user(user).read(['name'])
