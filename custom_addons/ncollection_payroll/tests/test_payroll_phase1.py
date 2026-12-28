# -*- coding: utf-8 -*-
"""Payroll phase 1 (synthetic data): bonuses and deductions, overtime kinds, sick tiers, payment, bank file,
dashboard, upgrade of an installed database."""
import base64
import importlib.util
from datetime import date, datetime

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import file_path

from .common import PayrollCase

OCT = (date(2026, 10, 1), date(2026, 10, 31))
DEC = (date(2026, 12, 1), date(2026, 12, 31))


@tagged('post_install', '-at_install', 'nc_payroll')
class TestPayrollPhase1(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('ncollection_payroll.rule_net').account_credit = cls.env['account.account'].create({
            'name': 'Salaries payable (test)', 'code': 'TSALPP', 'account_type': 'liability_payable',
            'reconcile': True})
        cls.Param = cls.env['ncollection.payroll.parameter']

    def _adjust(self, user=None, **vals):
        return self.env['ncollection.payroll.adjustment'].with_user(user or self.payroll_user).create({
            'name': 'Test', 'employee_id': self.employee.id, 'amount': 500.0, 'date_start': date(2026, 11, 1), **vals})

    def _attendance(self, check_in, check_out, hours):
        att = self.env['hr.attendance'].create({'employee_id': self.employee.id, 'check_in': check_in,
                                                'check_out': check_out})
        att.sudo().write({'validated_overtime_hours': hours})
        return att

    def _sick(self, first, last):
        kind = self.env['hr.leave.type'].create({'name': 'Sick (test)', 'nc_sick_leave': True,
                                                 'requires_allocation': False, 'request_unit': 'day'})
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee.id, 'holiday_status_id': kind.id, 'request_date_from': first,
            'request_date_to': last})
        leave.sudo().write({'state': 'validate'})
        return leave

    def _batch(self, slips_of=None):
        run = self.env['hr.payslip.run'].create({'name': 'Phase one', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slips = self.env['hr.payslip']
        for employee in slips_of or (self.employee | self.employee_b):
            slips |= self._slip(employee, run=run)
        run.with_user(self.payroll_manager).action_nc_submit()
        run.with_user(self.payroll_manager2).action_nc_approve()
        run.with_user(self.payroll_manager2).action_nc_confirm_payslips()
        return run, slips

    def _bank(self, employee, number='TEST0001', trusted=True):
        account = self.env['res.partner.bank'].create({'acc_number': number,
                                                       'partner_id': employee.work_contact_id.id})
        account.allow_out_payment = trusted
        employee.bank_account_ids = [(4, account.id)]
        return account

    # ------------------------------------------------------------------ bonuses and deductions
    def test_f01_bonus_once(self):
        bonus = self._adjust()
        slip = self._slip()
        self.assertEqual(self._line(slip, 'BONUS'), 500.0)
        self.assertEqual(self._line(slip, 'GROSS'), 13100.0)
        slip.compute_sheet()
        self.assertEqual(self._line(slip, 'BONUS'), 500.0, 'computing twice pays once')
        self.assertEqual(len(bonus.line_ids), 1)
        self.assertEqual(self._line(self._slip(), 'BONUS'), 0.0, 'a second payslip of the month does not repeat it')
        slip.action_payslip_done()
        self.assertEqual(bonus.state, 'done')
        self.assertEqual(self._line(self._slip(period=DEC), 'BONUS'), 0.0)
        slip.action_payslip_cancel()
        self.assertEqual(bonus.state, 'running', 'a cancelled payslip gives the bonus back')
        self.assertEqual(self._line(self._slip(), 'BONUS'), 500.0)

    def test_f02_deduction_until_total(self):
        ded = self._adjust(kind='deduction', duration='limited', amount=400.0, total_amount=600.0)
        first = self._slip()
        self.assertEqual(self._line(first, 'DEDUCTION'), -400.0)
        self.assertEqual(self._line(first, 'NET'), 12200.0)
        first.action_payslip_done()
        self.assertEqual((ded.applied_amount, ded.remaining_amount, ded.state), (400.0, 200.0, 'running'))
        second = self._slip(period=DEC)
        self.assertEqual(self._line(second, 'DEDUCTION'), -200.0, 'the last part is what remains')
        second.action_payslip_done()
        self.assertEqual((ded.remaining_amount, ded.state), (0.0, 'done'))

    def test_f03_unlimited_dates_and_several(self):
        self._adjust(duration='unlimited', amount=100.0, date_end=date(2026, 11, 30))
        self._adjust(duration='unlimited', amount=50.0)
        self.assertEqual(self._line(self._slip(period=OCT), 'BONUS'), 0.0)
        self.assertEqual(self._line(self._slip(), 'BONUS'), 150.0)
        self.assertEqual(self._line(self._slip(period=DEC), 'BONUS'), 50.0)
        wizard = self.env['ncollection.payroll.adjustment.multi'].with_user(self.payroll_user).create({
            'name': 'Both', 'employee_ids': [(6, 0, (self.employee | self.employee_b).ids)], 'amount': 10.0})
        action = wizard.action_create_records()
        self.assertEqual(self.env['ncollection.payroll.adjustment'].search_count(action['domain']), 2)

    def test_f04_adjustment_controls(self):
        adj = self._adjust(user=self.payroll_manager)
        with self.assertRaises(AccessError):
            adj.with_user(self.payroll_user).write({'state': 'done'})
        with self.assertRaises(AccessError):
            adj.with_user(self.plain).read(['amount'])
        with self.assertRaises(ValidationError):
            self._adjust(amount=-5.0)
        with self.assertRaises(ValidationError):
            self._adjust(duration='limited', amount=100.0, total_amount=50.0)
        stranger = self._employee('Out of scope (test)', 5000.0)
        with self.assertRaises(AccessError):
            self._adjust(employee_id=stranger.id)
        hidden = self._adjust(user=self.payroll_manager, employee_id=stranger.id)
        self.assertFalse(self.env['ncollection.payroll.adjustment'].with_user(self.payroll_user).search(
            [('id', '=', hidden.id)]))
        with self.assertRaises(AccessError):
            hidden.with_user(self.payroll_user).action_complete()
        self._slip()
        with self.assertRaises(UserError):
            adj.unlink()
        with self.assertRaises(UserError):
            adj.write({'kind': 'deduction'})
        with self.assertRaises(AccessError):
            adj.line_ids.with_user(self.payroll_manager).write({'amount': 1.0})

    def test_f05_structure_without_the_rule_refuses(self):
        self.structure.rule_ids -= self.env.ref('ncollection_payroll.rule_bonus')
        self._adjust()
        with self.assertRaises(UserError):
            self._slip()

    # ------------------------------------------------------------------ overtime
    def test_f06_overtime_kinds(self):
        self.employee.tz = 'UTC'
        self.company.write({'nc_overtime_rate': 1.25, 'nc_overtime_night_rate': 1.5, 'nc_overtime_rest_rate': 2.0})
        self._attendance(datetime(2026, 11, 3, 8), datetime(2026, 11, 3, 18), 2.0)     # Tuesday, day
        self._attendance(datetime(2026, 11, 4, 14), datetime(2026, 11, 5, 0), 3.0)     # last 3 h: 1 day + 2 night
        self._attendance(datetime(2026, 11, 7, 8), datetime(2026, 11, 7, 12), 4.0)     # Saturday
        slip = self._slip()
        hours = {line.code: line.amount for line in slip.input_line_ids}
        self.assertEqual((hours['OVERTIME_HOURS'], hours['OVERTIME_NIGHT_HOURS'], hours['OVERTIME_REST_HOURS']),
                         (3.0, 2.0, 4.0))
        hourly = 9000.0 / 30 / 8
        self.assertAlmostEqual(self._line(slip, 'OVERTIME'), 3 * hourly * 1.25, places=2)
        self.assertAlmostEqual(self._line(slip, 'OVERTIME_NIGHT'), 2 * hourly * 1.5, places=2)
        self.assertAlmostEqual(self._line(slip, 'OVERTIME_REST'), 4 * hourly * 2.0, places=2)

    def test_f07_unset_rates_and_old_structures_pay_as_before(self):
        self.employee.tz = 'UTC'
        self._attendance(datetime(2026, 11, 4, 14), datetime(2026, 11, 5, 0), 3.0)
        self._attendance(datetime(2026, 11, 7, 8), datetime(2026, 11, 7, 12), 4.0)
        before = 7 * 9000.0 / 30 / 8 * 1.25
        slip = self._slip()
        self.assertAlmostEqual(self._line(slip, 'GROSS'), 12600.0 + before, places=2)
        self.structure.rule_ids -= (self.env.ref('ncollection_payroll.rule_overtime_night')
                                    | self.env.ref('ncollection_payroll.rule_overtime_rest'))
        self.assertAlmostEqual(self._line(self._slip(), 'OVERTIME'), before, places=2)

    def _law(self, code, value):
        # country QZ does not exist in any localization module: the figures are this test's own
        return self.Param.create({'country_code': 'QZ', 'code': 'QZ_' + code, 'name': code, 'value': value,
                                  'date_from': date(2020, 1, 1), 'source': 'test'})

    def _law_country(self):
        self.company.country_id = self.env['res.country'].create({'name': 'Test law', 'code': 'QZ'})

    def test_f08_overtime_by_law_blocks_until_verified(self):
        self._law_country()
        self.employee.tz = 'UTC'
        self.company.nc_overtime_source = 'law'
        self.assertFalse(self._slip().nc_parameter_ids, 'no overtime, no parameter needed')
        for code, value in (('OT_DAY', 1.1), ('OT_NIGHT', 1.3), ('OT_REST', 1.9), ('OT_NIGHT_FROM', 20),
                            ('OT_NIGHT_TO', 6)):
            self._law(code, value)
        self._attendance(datetime(2026, 11, 3, 12), datetime(2026, 11, 3, 22), 3.0)      # 1 day + 2 night (from 20)
        slip = self._slip()
        hourly = 9000.0 / 30 / 8
        self.assertAlmostEqual(self._line(slip, 'OVERTIME'), hourly * 1.1, places=2)
        self.assertAlmostEqual(self._line(slip, 'OVERTIME_NIGHT'), 2 * hourly * 1.3, places=2)
        self.assertTrue(slip.nc_unverified_parameters)
        self.assertNotIn('QZ_OT_REST', slip.nc_parameter_ids.mapped('code'))

    # ------------------------------------------------------------------ sick leave
    def test_f09_sick_leave_tiers(self):
        self._law_country()
        for code, value in (('SICK_TIERS', 2), ('SICK_T1_DAYS', 10), ('SICK_T1_RATE', 1), ('SICK_T2_DAYS', 5),
                            ('SICK_T2_RATE', 0.5)):
            self._law(code, value)
        self._sick(date(2026, 10, 25), date(2026, 11, 13))   # 20 days: 7 in October, 13 in November
        daily = 12600.0 / 30
        october = self._slip(period=OCT)
        self.assertEqual(self._line(october, 'SICK'), 0.0, 'the first tier is fully paid')
        slip = self._slip()
        self.assertEqual({ln.code: ln.amount for ln in slip.input_line_ids}['SICK_DAYS'], 13.0)
        # November: 3 days left of tier 1 (100%), 5 days of tier 2 (50%), 5 days beyond (0%) = 7.5 days lost
        self.assertAlmostEqual(self._line(slip, 'SICK'), -7.5 * daily, places=2)
        self.assertAlmostEqual(self._line(slip, 'NET'), 12600.0 - 7.5 * daily, places=2)
        self.assertTrue(slip.nc_unverified_parameters)

    def test_f10_sick_leave_without_tiers_is_paid(self):
        self._law_country()
        self._sick(date(2026, 11, 2), date(2026, 11, 20))
        self.assertEqual(self._line(self._slip(), 'NET'), 12600.0)

    # ------------------------------------------------------------------ payment
    def test_f11_payment_state_follows_the_accounts(self):
        run, slips = self._batch()
        self.assertEqual(set(slips.mapped('nc_payment_state')), {'not_paid'})
        self.assertEqual(run.nc_payment_state, 'not_paid')
        slip = slips[0]
        with self.assertRaises(AccessError):
            slip.with_user(self.payroll_user).action_nc_register_payment()
        with self.assertRaises(UserError):
            slip.with_user(self.payroll_manager).action_nc_mark_paid()       # a payable exists: pay it
        with self.assertRaises(AccessError):
            slip.with_user(self.payroll_manager).write({'nc_paid_by_hand': True})
        action = slip.with_user(self.payroll_manager).action_nc_register_payment()
        bank = self.env['account.journal'].search([('type', '=', 'bank'), ('company_id', '=', self.company.id)],
                                                  limit=1)
        self.env['account.payment.register'].with_user(self.payroll_manager).with_context(action['context']).create(
            {'journal_id': bank.id})._create_payments()
        self.assertEqual(slip.nc_payment_state, 'paid')
        self.assertEqual(run.nc_payment_state, 'partial')
        slip._nc_salary_payable_lines().remove_move_reconcile()
        self.assertEqual(slip.nc_payment_state, 'not_paid', 'undoing the payment undoes the state')

    def test_f12_mark_as_paid_without_a_payable(self):
        self.env.ref('ncollection_payroll.rule_net').account_credit = self.acc_payable      # a current liability
        run, slips = self._batch()
        with self.assertRaises(AccessError):
            slips[0].with_user(self.payroll_user).action_nc_mark_paid()
        run.with_user(self.payroll_manager).action_nc_mark_paid()
        self.assertEqual(run.nc_payment_state, 'paid')
        self.assertEqual(slips.nc_paid_by, self.payroll_manager)
        with self.assertRaises(UserError):
            slips[0].with_user(self.payroll_manager).action_payslip_cancel()
        slips[0].with_user(self.payroll_manager).action_nc_unmark_paid()
        self.assertEqual(slips[0].nc_payment_state, 'not_paid')
        slips[0].with_user(self.payroll_manager).action_payslip_cancel()

    def _file(self, record, user=None, **vals):
        action = record.with_user(user or self.payroll_manager).action_nc_payment_file()
        wizard = self.env[action['res_model']].with_user(user or self.payroll_manager).browse(action['res_id'])
        wizard.write({'file_format': 'csv', **vals})
        wizard.action_generate()
        return base64.b64decode(wizard.file_data).decode('utf-8-sig'), wizard

    def test_f13_bank_file(self):
        run, slips = self._batch()
        self._bank(self.employee, 'TEST0001')
        with self.assertRaises(UserError) as missing:
            self._file(run)
        self.assertIn('Test Employee B', str(missing.exception))
        self.assertNotIn('Test Employee A', str(missing.exception))
        account = self._bank(self.employee_b, 'TEST0002', trusted=False)
        with self.assertRaises(UserError):
            self._file(run)
        account.allow_out_payment = True
        self.employee_b.work_contact_id.name = '=cmd()'
        account.acc_holder_name = '=cmd()'
        text, wizard = self._file(run)
        rows = text.strip().split('\r\n')
        self.assertEqual(len(rows), 3)
        self.assertIn('TEST0001', rows[1])
        self.assertIn('12600.00', rows[1])
        self.assertIn("'=cmd()", rows[2], 'a formula is written as text')
        self.assertTrue(run.message_ids.filtered(lambda m: 'Payment file made' in (m.body or '')))
        with self.assertRaises(AccessError):
            slips.with_user(self.payroll_user).action_nc_payment_file()
        with self.assertRaises(AccessError):
            wizard.with_user(self.payroll_user).read(['file_data'])

    def test_f14_bank_file_split_and_draft(self):
        with self.assertRaises(UserError):
            self._slip().with_user(self.payroll_manager).action_nc_payment_file()
        run, slips = self._batch(self.employee_b)
        first, second = self._bank(self.employee_b, 'TEST0003'), self._bank(self.employee_b, 'TEST0004')
        self.employee_b.salary_distribution = {
            str(first.id): {'amount': 1000.0, 'amount_is_percentage': False, 'sequence': 1},
            str(second.id): {'amount': 100.0, 'amount_is_percentage': True, 'sequence': 2}}
        self.assertEqual(dict(slips._nc_bank_split()), {first: 1000.0, second: 5000.0})
        text, _wizard = self._file(slips)
        self.assertIn('1000.00', text)
        self.assertIn('5000.00', text)

    def test_f17_batch_journal_and_empty_payslips(self):
        journal = self.env['account.journal'].create({'name': 'Salaries P1 (test)', 'code': 'TSP1', 'type': 'general',
                                                      'company_id': self.company.id})
        self.company.nc_payroll_journal_id = journal
        run = self.env['hr.payslip.run'].create({'name': 'Empty', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        self.assertEqual(run.journal_id, journal)
        self.structure.rule_ids = False
        slip = self._slip(run=run)
        self.assertFalse(slip.line_ids)
        with self.assertRaises(UserError) as error:
            run.with_user(self.payroll_manager).action_nc_submit()
        self.assertIn(self.employee.name, str(error.exception))

    def test_f18_payroll_settings_for_the_payroll_manager_only(self):
        Settings = self.env['ncollection.payroll.settings']
        with self.assertRaises(AccessError):
            self.company.with_user(self.payroll_manager).write({'nc_overtime_rate': 3.0})
        screen = Settings.with_user(self.payroll_manager).create({})
        self.assertEqual(screen.nc_overtime_rate, self.company.nc_overtime_rate)
        name = self.company.name
        screen.write({'nc_overtime_night_rate': 1.7, 'nc_payroll_journal_id': self.company.nc_payroll_journal_id.id})
        screen.action_save()
        self.assertEqual((self.company.nc_overtime_night_rate, self.company.name), (1.7, name))
        with self.assertRaises(AccessError):
            Settings.with_user(self.payroll_user).create({})
        with self.assertRaises(AccessError):
            screen.sudo(False).with_user(self.payroll_user).action_save()
        other = self.env['res.company'].create({'name': 'Other company (test)'})
        with self.assertRaises(AccessError):
            Settings.with_user(self.payroll_manager).create({'company_id': other.id}).action_save()
        with self.assertRaises(ValidationError):
            Settings.with_user(self.payroll_manager).create({'nc_payroll_month_days': 0}).action_save()

    # ------------------------------------------------------------------ dashboard
    def test_f15_dashboard_scope_and_warnings(self):
        stranger = self._employee('Hidden employee (test)', 5000.0)
        stranger.version_id.contract_date_start = False
        data = self.env['hr.payslip'].with_user(self.payroll_manager).nc_payroll_dashboard()
        found = {w['key']: w for w in data['warnings']}
        self.assertIn('no_contract', found)
        self.assertIn('no_bank', found)
        opened = self.env['hr.employee'].with_user(self.payroll_manager).search(
            found['no_contract']['action']['domain'])
        self.assertIn(stranger, opened)
        self.assertEqual(len(data['months']), 6)
        officer = self.env['hr.payslip'].with_user(self.payroll_user).nc_payroll_dashboard()
        self.assertFalse(officer['runs'])
        self.assertNotIn('Hidden employee (test)', str(officer))
        self.assertNotIn(stranger.id, str(officer) and [
            i for w in officer['warnings'] if w['action']['res_model'] == 'hr.employee'
            for i in w['action']['domain'][0][2]])
        with self.assertRaises(AccessError):
            self.env['hr.payslip'].with_user(self.plain).nc_payroll_dashboard()

    # ------------------------------------------------------------------ upgrade
    def test_f16_upgrade_adds_the_rules_with_accounts(self):
        names = ('rule_overtime_night', 'rule_overtime_rest', 'rule_bonus', 'rule_sick', 'rule_deduction')
        rules = self.env['hr.salary.rule'].union(*(self.env.ref('ncollection_payroll.' + n) for n in names))
        self.structure.rule_ids -= rules
        rules.write({'account_debit': False, 'account_credit': False})
        own = self.env.ref('ncollection_payroll.rule_bonus')
        own.account_debit = self.acc_loan
        spec = importlib.util.spec_from_file_location('nc_payroll_post', file_path(
            'ncollection_payroll/migrations/19.0.1.9.0/post-migration.py'))
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        for _run in range(2):
            script.migrate(self.env.cr, '19.0.1.8.0')
            self.env.invalidate_all()
            self.assertEqual(rules & self.structure.rule_ids, rules)
            self.assertEqual((rules - own).account_debit, self.acc_expense)
            self.assertEqual(own.account_debit, self.acc_loan, 'an account somebody set is kept')
