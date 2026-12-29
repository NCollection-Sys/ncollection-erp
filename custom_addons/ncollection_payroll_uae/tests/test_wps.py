# -*- coding: utf-8 -*-
"""WPS salary information file (synthetic identifiers), overtime and sick tiers of the UAE parameters."""
import base64
from datetime import date

from odoo.addons.ncollection_payroll.tests.common import PayrollCase
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged


@tagged('post_install', '-at_install', 'nc_payroll')
class TestWPS(PayrollCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        aed = ref('base.AED')
        aed.active = True
        cls.company = cls.env['res.company'].create({'name': 'WPS company (test)', 'currency_id': aed.id,
                                                     'country_id': ref('base.ae').id})
        cls.env.user.company_ids += cls.company
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids))
        cls.company = cls.company.with_env(cls.env)
        cls.structure = cls.structure.with_env(cls.env)
        cls.structure.company_id = cls.company
        Account = cls.env['account.account']
        expense = Account.create({'name': 'Salary (test)', 'code': 'WSALX', 'account_type': 'expense'})
        payable = Account.create({'name': 'Payable (test)', 'code': 'WSALP', 'account_type': 'liability_payable',
                                  'reconcile': True})
        for rule in cls.structure.rule_ids.filtered(lambda r: r.code not in ('GROSS', 'NET')):
            rule.account_debit = expense
        cls.env.ref('ncollection_payroll.rule_net').account_credit = payable
        cls.company.nc_payroll_journal_id = cls.env['account.journal'].create(
            {'name': 'Salaries (test)', 'code': 'WSAL', 'type': 'general', 'company_id': cls.company.id})
        cls.bank = cls.env['res.bank'].create({'name': 'Bank (test)', 'nc_routing_code': '123456789'})
        cls.employee = cls._employee('WPS A', 9000.0, housing=3000.0, transport=600.0)
        cls.employee_b = cls._employee('WPS B', 6000.0)
        cls.company.nc_wps_employer_id = '654321'
        cls.company.nc_wps_bank_id = cls._account(cls.company.partner_id, 'AE070331234567890123456')
        for index, employee in enumerate((cls.employee, cls.employee_b)):
            employee.nc_mohre_person_id = '99%d' % index
            employee.bank_account_ids = cls._account(employee.work_contact_id, 'AE07033123456789012345%d' % index)

    @classmethod
    def _account(cls, partner, iban):
        account = cls.env['res.partner.bank'].create({'acc_number': iban, 'partner_id': partner.id,
                                                      'bank_id': cls.bank.id})
        account.allow_out_payment = True
        return account

    def _confirmed(self):
        run = self.env['hr.payslip.run'].create({'name': 'November, pay', 'date_start': self.period[0],
                                                 'date_end': self.period[1]})
        slips = self._slip(run=run) | self._slip(self.employee_b, run=run)
        run.sudo().write({'nc_approval_state': 'approved'})
        for slip in slips:
            slip.with_context(without_compute_sheet=True).action_payslip_done()
        return run

    def _sif(self, run):
        action = run.action_nc_payment_file()
        wizard = self.env[action['res_model']].browse(action['res_id'])
        self.assertEqual(wizard.file_format, 'wps')
        wizard.action_generate()
        return base64.b64decode(wizard.file_data).decode('ascii'), wizard

    def test_w01_file_layout(self):
        text, wizard = self._sif(self._confirmed())
        self.assertRegex(wizard.file_name, r'^0000000654321\d{12}\.SIF$')
        self.assertTrue(text.endswith('\r\n'))
        rows = [row.split(',') for row in text.strip().split('\r\n')]
        self.assertEqual([row[0] for row in rows], ['EDR', 'EVP', 'EDR', 'SCR'])
        self.assertEqual(rows[0], ['EDR', '00000000000990', '123456789', 'AE070331234567890123450', '2026-11-01',
                                   '2026-11-30', '30', '9000.00', '3600.00', '0'])
        self.assertEqual(rows[1], ['EVP', '00000000000990', '123456789', '3000.00', '600.00', '0.00', '0.00', '0.00',
                                   '0.00', '0.00'])
        self.assertEqual(rows[2][7:], ['6000.00', '0.00', '0'])
        self.assertEqual((rows[3][1], rows[3][2], rows[3][5:]), (
            '0000000654321', '123456789', ['112026', '2', '18600.00', 'AED', 'November pay']))
        self.assertEqual(len(rows[3]), 10)

    def test_w02_deduction_larger_than_the_basic(self):
        self.env['ncollection.payroll.adjustment'].create({
            'name': 'Big', 'employee_id': self.employee.id, 'kind': 'deduction', 'amount': 10000.0,
            'company_id': self.company.id, 'date_start': date(2026, 11, 1)})
        text, _wizard = self._sif(self._confirmed())
        row, extra = [line.split(',') for line in text.split('\r\n')[:2]]
        self.assertEqual(row[7:9], ['0.00', '2600.00'], 'never a negative amount')
        self.assertAlmostEqual(sum(float(x) for x in extra[3:]), 2600.0)

    def test_w03_everything_missing_is_listed(self):
        run = self._confirmed()
        self.employee.nc_mohre_person_id = False
        self.employee_b.bank_account_ids.acc_number = 'NOTANIBAN'
        self.company.nc_wps_employer_id = False
        with self.assertRaises(UserError) as error:
            self._sif(run)
        message = str(error.exception)
        for part in ('WPS A', 'WPS B', 'establishment'):
            self.assertIn(part, message)

    def test_w04_identifiers_are_checked(self):
        with self.assertRaises(ValidationError):
            self.bank.nc_routing_code = '12'
        with self.assertRaises(ValidationError):
            self.employee.nc_mohre_person_id = 'ABC'
        with self.assertRaises(ValidationError):
            self.company.nc_wps_employer_id = '12345678901234'

    def test_w06_settings_screen_saves_the_wps_data(self):
        self.company.nc_wps_employer_id = False
        screen = self.env['ncollection.payroll.settings'].create({'nc_wps_employer_id': '777'})
        self.assertEqual(screen.nc_wps_bank_id, self.company.nc_wps_bank_id)
        screen.action_save()
        self.assertEqual(self.company.nc_wps_employer_id, '777')

    def test_w05_sick_tiers_of_the_country(self):
        kind = self.env['hr.leave.type'].create({'name': 'Sick (test)', 'nc_sick_leave': True,
                                                 'requires_allocation': False, 'request_unit': 'day'})
        leave = self.env['hr.leave'].with_context(leave_skip_state_check=True).create({
            'employee_id': self.employee_b.id, 'holiday_status_id': kind.id,
            'request_date_from': date(2026, 11, 1), 'request_date_to': date(2026, 11, 20)})
        leave.sudo().write({'state': 'validate'})
        slip = self._slip(self.employee_b)
        # 15 days full, 5 days at half pay = 2.5 days lost
        self.assertAlmostEqual(self._line(slip, 'SICK'), -2.5 * 6000.0 / 30, places=2)
        self.assertTrue(slip.nc_unverified_parameters)
