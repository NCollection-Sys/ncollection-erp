# -*- coding: utf-8 -*-
"""Payroll acceptance (synthetic data only). Numbered P1.. as in docs/markdown/PAYROLL.md."""
from datetime import date, datetime

from odoo.exceptions import AccessError, RedirectWarning, UserError
from odoo.tests import tagged

from .common import PayrollCase


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayroll(PayrollCase):

    # P1 gross / net from contract wage and allowances
    def test_p01_gross_and_net(self):
        slip = self._slip()
        self.assertEqual(self._line(slip, 'BASIC'), 9000.0)
        self.assertEqual(self._line(slip, 'HOUSING'), 3000.0)
        self.assertEqual(self._line(slip, 'TRANSPORT'), 600.0)
        self.assertEqual(self._line(slip, 'GROSS'), 12600.0)
        self.assertEqual(self._line(slip, 'NET'), 12600.0)
        self.assertEqual(slip.journal_id, self.journal, "salary journal from the company, never OCA's guess")

    # P2 overtime: validated hours x hourly wage x company multiplier
    def test_p02_overtime(self):
        att = self.env['hr.attendance'].create({'employee_id': self.employee.id,
                                                'check_in': datetime(2026, 11, 3, 6),
                                                'check_out': datetime(2026, 11, 3, 18)})
        att.sudo().write({'validated_overtime_hours': 4.0})
        slip = self._slip()
        hourly = 9000.0 / 30 / 8
        self.assertAlmostEqual(self._line(slip, 'OVERTIME'), 4.0 * hourly * 1.25, places=2)
        self.assertAlmostEqual(self._line(slip, 'GROSS'), 12600.0 + 4.0 * hourly * 1.25, places=2)

    # P3 unpaid leave: days x daily wage, only the part inside the period
    def test_p03_unpaid_leave(self):
        leave_type = self.env['hr.leave.type'].create({'name': 'Unpaid (test)', 'unpaid': True,
                                                       'requires_allocation': False, 'request_unit': 'day'})
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id, 'holiday_status_id': leave_type.id,
            'request_date_from': date(2026, 11, 9), 'request_date_to': date(2026, 11, 10)})
        leave.sudo().write({'state': 'validate'})
        slip = self._slip()
        days = leave.number_of_days
        self.assertGreater(days, 0)
        self.assertAlmostEqual(self._line(slip, 'UNPAID'), -9000.0 / 30 * days, places=2)
        self.assertAlmostEqual(self._line(slip, 'NET'), 12600.0 - 9000.0 / 30 * days, places=2)

    def _loan(self, amount, count, kind='loan', start=date(2026, 11, 1)):
        loan = self.env['ncollection.payroll.loan'].with_user(self.payroll_user).create({
            'employee_id': self.employee.id, 'amount': amount, 'installment_count': count, 'kind': kind,
            'date_start': start})
        loan.action_submit()
        loan.with_user(self.payroll_manager).action_approve()
        return loan

    # P4 loan: four eyes, installments, deduction, paid on confirmation, never twice
    def test_p04_loan_installments(self):
        loan = self.env['ncollection.payroll.loan'].with_user(self.payroll_manager).create({
            'employee_id': self.employee.id, 'amount': 3000.0, 'installment_count': 3,
            'date_start': date(2026, 11, 1)})
        loan.action_submit()
        with self.assertRaises(AccessError):
            loan.with_user(self.payroll_manager).action_approve()       # the submitter
        with self.assertRaises(AccessError):
            loan.with_user(self.payroll_user).action_approve()          # not a manager
        loan.with_user(self.payroll_manager2).action_approve()
        self.assertEqual(loan.line_ids.mapped('amount'), [1000.0, 1000.0, 1000.0])
        slip = self._slip()
        self.assertEqual(self._line(slip, 'LOAN'), -1000.0)
        self.assertEqual(self._line(slip, 'NET'), 11600.0)
        slip.action_payslip_done()
        self.assertEqual(loan.balance, 2000.0)
        again = self._slip()                                             # a second slip for the same month
        self.assertEqual(self._line(again, 'LOAN'), 0.0, "an installment is never deducted twice")
        with self.assertRaises(UserError):
            loan.write({'amount': 1.0})

    # P5 salary advance: one installment, repaid -> state repaid
    def test_p05_advance(self):
        advance = self._loan(1500.0, 1, kind='advance')
        slip = self._slip()
        self.assertEqual(self._line(slip, 'ADVANCE'), -1500.0)
        slip.action_payslip_done()
        self.assertEqual(advance.state, 'repaid')

    # P6 cancelling a confirmed payslip releases its installment (and reverses the entry)
    def test_p06_cancel_releases_installment(self):
        loan = self._loan(2000.0, 2)
        slip = self._slip()
        slip.action_payslip_done()
        self.assertTrue(slip.move_id)
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', True)
        move = slip.move_id
        slip.action_payslip_cancel()
        self.assertEqual(slip.state, 'cancel')
        self.assertFalse(move.exists() and move.state == 'posted' and not move.reversal_move_ids,
                         "the salary entry is removed or reversed")
        self.assertFalse(loan.line_ids.filtered('paid'))
        self.assertEqual(loan.balance, 2000.0)

    # P7 batch: confirmation refused before approval; submitter cannot approve; approved batch posts balanced entries
    def test_p07_batch_four_eyes_and_posting(self):
        run = self.env['hr.payslip.run'].create({'name': 'Nov 2026 (test)', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slips = self._slip(run=run) | self._slip(self.employee_b, run=run)
        with self.assertRaises(UserError):
            slips[0].action_payslip_done()
        run.with_user(self.payroll_manager).action_nc_submit()
        with self.assertRaises(AccessError):
            run.with_user(self.payroll_manager).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_approve()
        self.assertEqual(run.nc_total_net, 12600.0 + 6000.0)
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        self.assertEqual(set(slips.mapped('state')), {'done'})
        for slip in slips:
            move = slip.move_id
            self.assertEqual(move.state, 'posted')
            self.assertEqual(move.journal_id, self.journal)
            self.assertAlmostEqual(sum(move.line_ids.mapped('debit')), sum(move.line_ids.mapped('credit')), places=2)
        payable = self.env['account.move.line'].search([('move_id', 'in', slips.move_id.ids),
                                                        ('account_id', '=', self.acc_payable.id)])
        self.assertAlmostEqual(sum(payable.mapped('credit')), 18600.0, places=2)

    # P8 an unverified legal parameter blocks approval; verification needs a manager and a source
    def test_p08_parameters_gate(self):
        Param = self.env['ncollection.payroll.parameter']
        param = Param.create({'country_code': 'ZZ', 'code': 'ZZ_RATE', 'name': 'Test rate', 'value': 0.1,
                              'date_from': date(2026, 1, 1)})
        rule = self.env['hr.salary.rule'].create({
            'name': 'Param test', 'code': 'ZZT', 'sequence': 150,
            'category_id': self.env.ref('ncollection_payroll.cat_ded').id, 'amount_select': 'code',
            'amount_python_compute': "result = -categories.BASIC * payroll.param('ZZ_RATE', 'ZZ')"})
        self.structure.rule_ids = [(4, rule.id)]
        run = self.env['hr.payslip.run'].create({'name': 'Param (test)', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slip = self._slip(run=run)
        self.assertEqual(self._line(slip, 'ZZT'), -900.0)
        self.assertEqual(slip.nc_parameter_ids, param)
        run.with_user(self.payroll_manager).action_nc_submit()
        with self.assertRaises(RedirectWarning):
            run.with_user(self.payroll_manager2).action_nc_approve()
        with self.assertRaises(AccessError):
            param.with_user(self.payroll_user).action_verify()
        with self.assertRaises(UserError):
            param.with_user(self.payroll_manager).action_verify()       # no source recorded
        param.source = 'Test source'
        param.with_user(self.payroll_manager).action_verify()
        run.with_user(self.payroll_manager2).action_nc_approve()
        param.value = 0.2
        self.assertFalse(param.verified, "a changed value must be verified again")
        with self.assertRaises(UserError):
            Param._nc_get('ZZ', 'ZZ_RATE', date(2025, 1, 1))             # nothing in force: error, never 0

    # P9 confidentiality: an ordinary employee reads no payslip, loan, parameter or salary component
    def test_p09_confidentiality(self):
        slip = self._slip()
        self._loan(500.0, 1)
        for model in ('hr.payslip', 'hr.payslip.line', 'ncollection.payroll.loan', 'ncollection.payroll.parameter',
                      'hr.payslip.run'):
            with self.assertRaises(AccessError, msg=model):
                self.env[model].with_user(self.plain).search_read([], ['id'], limit=1)
        with self.assertRaises(AccessError):
            self.employee.version_id.with_user(self.plain).read(['nc_housing_allowance'])
        self.assertTrue(slip.with_user(self.payroll_manager).read(['net_wage'] if 'net_wage' in slip._fields
                                                                  else ['number']))

    # P10 company isolation
    def test_p10_company_isolation(self):
        other = self.env['res.company'].create({'name': 'Payroll Other Co (test)'})
        emp = self.env['hr.employee'].create({'name': 'Other Co Employee', 'company_id': other.id})
        loan = self.env['ncollection.payroll.loan'].create({'employee_id': emp.id, 'company_id': other.id,
                                                            'amount': 100.0})
        self.payroll_manager.write({'company_ids': [(6, 0, self.company.ids)], 'company_id': self.company.id})
        found = self.env['ncollection.payroll.loan'].with_user(self.payroll_manager).search([('id', '=', loan.id)])
        self.assertFalse(found)

    # P11 confirmation needs a payroll manager; an approved batch is frozen; no context key skips the parameter gate
    def test_p11_confirmation_rights_and_frozen_batch(self):
        slip = self._slip()
        with self.assertRaises(AccessError):
            slip.with_user(self.payroll_user).action_payslip_done()
        run = self.env['hr.payslip.run'].create({'name': 'Frozen (test)', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        in_run = self._slip(run=run)
        run.with_user(self.payroll_manager).action_nc_submit()
        with self.assertRaises(UserError):
            self._slip(self.employee_b, run=run)                         # no slip joins a submitted batch
        run.with_user(self.payroll_manager2).action_nc_approve()
        with self.assertRaises(UserError):
            in_run.compute_sheet()                                       # approved figures cannot be recomputed
        Param = self.env['ncollection.payroll.parameter']
        Param.create({'country_code': 'ZZ', 'code': 'ZZ_X', 'name': 'X', 'value': 1.0, 'date_from': date(2026, 1, 1)})
        rule = self.env['hr.salary.rule'].create({
            'name': 'X', 'code': 'ZZX', 'sequence': 150, 'category_id': self.env.ref('ncollection_payroll.cat_ded').id,
            'amount_select': 'code', 'amount_python_compute': "result = -payroll.param('ZZ_X', 'ZZ')"})
        self.structure.rule_ids = [(4, rule.id)]
        lone = self._slip(self.employee_b)
        self.assertTrue(lone.nc_unverified_parameters)
        with self.assertRaises(UserError):
            lone.with_user(self.payroll_manager).with_context(nc_batch_approved=True).action_payslip_done()

    # P12 the review's bypasses: direct RPC-style writes of approval fields are refused; a value's author cannot verify
    def test_p12_no_direct_approval_writes(self):
        Loan = self.env['ncollection.payroll.loan'].with_user(self.payroll_user)
        with self.assertRaises(AccessError):
            Loan.create({'employee_id': self.employee.id, 'amount': 10.0, 'state': 'approved'})
        loan = Loan.create({'employee_id': self.employee.id, 'amount': 10.0})
        loan.action_submit()
        for vals in ({'state': 'approved'}, {'approved_by': self.payroll_manager.id},
                     {'submitted_by': self.payroll_manager2.id}):
            with self.assertRaises(AccessError):
                loan.write(vals)
        run = self.env['hr.payslip.run'].create({'name': 'Direct (test)', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        with self.assertRaises(AccessError):
            run.with_user(self.payroll_manager).write({'nc_approval_state': 'approved'})
        slip = self._slip()
        with self.assertRaises(AccessError):
            slip.with_user(self.payroll_manager).write({'nc_parameter_ids': [(5, 0, 0)]})
        Param = self.env['ncollection.payroll.parameter'].with_user(self.payroll_manager)
        with self.assertRaises(AccessError):
            Param.create({'country_code': 'ZZ', 'code': 'ZZ_V', 'name': 'V', 'value': 1, 'date_from': date(2026, 1, 1),
                          'verified': True})
        param = Param.create({'country_code': 'ZZ', 'code': 'ZZ_V', 'name': 'V', 'value': 1,
                              'date_from': date(2026, 1, 1), 'source': 'Test'})
        with self.assertRaises(AccessError):
            param.write({'verified': True})
        with self.assertRaises(AccessError):
            param.action_verify()                                        # the author of the value
        param.with_user(self.payroll_manager2).action_verify()
        self.assertTrue(param.verified)

    # P13 a loan cannot name an employee of another company
    def test_p13_loan_employee_company(self):
        other = self.env['res.company'].create({'name': 'Loan Other Co (test)'})
        emp = self.env['hr.employee'].create({'name': 'Other Co Employee 2', 'company_id': other.id})
        with self.assertRaises(UserError):
            self.env['ncollection.payroll.loan'].create({'employee_id': emp.id, 'company_id': self.company.id,
                                                         'amount': 10.0})

    def test_p14_arabic_application_and_level_names(self):
        """Payroll is "الرواتب" in Arabic, and so are its two levels in Roles & Permissions."""
        if not self.env['res.lang']._lang_get('ar_001'):
            self.env['res.lang']._activate_lang('ar_001')
        privilege = self.env.ref('payroll.res_groups_privilege_payroll')
        menu = self.env.ref('payroll.payroll_menu_root')
        privilege.with_context(lang='ar_001').name = 'الأجور'
        menu.with_context(lang='ar_001').name = 'الأجور'
        self.env['ir.module.module']._load_module_terms(['payroll'], ['ar_001'])
        self.assertEqual(privilege.with_context(lang='ar_001').name, 'الرواتب')
        self.assertEqual(menu.with_context(lang='ar_001').name, 'الرواتب')
        Profile = self.env['ncollection.permission.profile']
        Profile._nc_discover(force=True)
        level_groups = [self.env.ref(x).id for x in ('payroll.group_payroll_user', 'payroll.group_payroll_manager')]
        levels = Profile.search([('source_group_id', 'in', level_groups)])
        self.assertEqual(len(levels), 2)
        for level in levels.with_context(lang='ar_001'):
            self.assertTrue(level.name.startswith('الرواتب: '), level.name)
        # directive five, 13: Payroll Officer / Payroll Manager read as such in Arabic (OCA's 'موظف' = employee)
        officer = self.env.ref('payroll.group_payroll_user')
        officer.with_context(lang='ar_001').name = 'موظف'
        self.env['ir.module.module']._load_module_terms(['payroll'], ['ar_001'])
        self.assertEqual(officer.with_context(lang='ar_001').name, 'مسؤول')
        self.assertEqual(self.env.ref('payroll.group_payroll_manager').with_context(lang='ar_001').name, 'مدير')
        names = sorted(levels.with_context(lang='ar_001').mapped('name'))
        self.assertEqual(names, ['الرواتب: مدير', 'الرواتب: مسؤول'])
        # a name the tenant changed is left alone
        privilege.with_context(lang='ar_001').name = 'رواتبنا'
        self.env['ir.module.module']._load_module_terms(['ncollection_payroll'], ['ar_001'])
        self.assertEqual(privilege.with_context(lang='ar_001').name, 'رواتبنا')

    def _posted_batch_on_payable(self):
        """A confirmed batch whose NET rule credits a reconcilable Payable account (how salaries get paid)."""
        payable = self.env['account.account'].create({'name': 'Salaries payable (test)', 'code': 'TSALPP',
                                                      'account_type': 'liability_payable', 'reconcile': True})
        self.env.ref('ncollection_payroll.rule_net').account_credit = payable
        run = self.env['hr.payslip.run'].create({'name': 'Pay (test)', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slips = self._slip(run=run) | self._slip(self.employee_b, run=run)
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        return run, slips, payable

    # P15 salaries are paid with Odoo's own Register Payment and reconciled; nothing left open
    def test_p15_pay_salaries_and_reconcile(self):
        run, slips, payable = self._posted_batch_on_payable()
        with self.assertRaises(AccessError):
            run.with_user(self.payroll_user).action_nc_register_payment()
        action = run.with_user(self.payroll_manager2).action_nc_register_payment()
        bank = self.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', self.company.id)],
                                                  limit=1)
        wizard = self.env['account.payment.register'].with_context(action['context']).create(
            {'journal_id': bank.id, 'group_payment': False})
        wizard._create_payments()
        lines = slips._nc_salary_payable_lines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(all(lines.mapped('reconciled')))
        with self.assertRaises(UserError):   # nothing left to pay
            run.with_user(self.payroll_manager2).action_nc_register_payment()

    # P16 cancelling a confirmed payslip REVERSES its entry (never deletes it); refused once the salary is paid
    def test_p16_cancel_reverses_never_deletes(self):
        run, slips, payable = self._posted_batch_on_payable()
        self.env['ir.config_parameter'].sudo().set_param('payroll.allow_cancel_payslips', 'True')
        slip = slips[0]
        move = slip.move_id
        slip.action_payslip_cancel()
        self.assertTrue(move.exists(), 'a posted salary entry must never be deleted')
        self.assertEqual(move.state, 'posted')
        self.assertTrue(all(move.line_ids.filtered(lambda ln: ln.account_id == payable).mapped('reconciled')))
        reversal = self.env['account.move'].search([('reversed_entry_id', '=', move.id)])
        self.assertEqual(reversal.state, 'posted')
        self.assertEqual(slip.state, 'cancel')
        # the other one is paid: cancelling it is refused until the payment is unreconciled
        other = slips[1]
        bank = self.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', self.company.id)],
                                                  limit=1)
        self.env['account.payment.register'].with_context(
            active_model='account.move.line', active_ids=other._nc_salary_payable_lines().ids).create(
            {'journal_id': bank.id})._create_payments()
        with self.assertRaises(UserError):
            other.action_payslip_cancel()
        self.assertEqual(other.move_id.state, 'posted')

    # P17 a REVOKED Payroll is refused at the ORM (Ring 2), not only hidden: the OCA models the native layer extends
    # and the native ncollection.payroll.* models both follow the licence; data is kept and reachable on re-grant
    def test_p17_revoked_licence_refused_at_orm(self):
        Config = self.env['ncollection.workspace.config'].sudo()
        Config.search([]).unlink()
        loan = self.env['ncollection.payroll.loan'].create(
            {'employee_id': self.employee.id, 'amount': 300.0, 'installment_count': 1})
        Config.create({'allowed_module_names': 'hr'})  # Payroll NOT licensed
        self.env.registry.clear_cache()
        try:
            for model in ('hr.payslip', 'hr.payslip.run', 'ncollection.payroll.loan', 'ncollection.payroll.parameter'):
                with self.assertRaises(AccessError, msg=model):
                    self.env[model].with_user(self.payroll_manager).check_access('read')
            self.env['hr.employee'].with_user(self.payroll_manager).check_access('read')  # licensed hr stays open
            self.assertTrue(loan.exists(), 'revocation never deletes data')
            Config.search([]).allowed_module_names = 'hr,ncollection_payroll'
            self.env.registry.clear_cache()
            self.env['ncollection.payroll.loan'].with_user(self.payroll_manager).check_access('read')
            self.env['hr.payslip'].with_user(self.payroll_manager).check_access('read')
        finally:
            self.env.registry.clear_cache()
