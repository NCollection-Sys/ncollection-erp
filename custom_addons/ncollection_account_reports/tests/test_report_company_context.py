# -*- coding: utf-8 -*-
"""QA-B (release twelve): a report for an AUTHORIZED company that is not ticked in the company switcher shows that
company's real figures (never its name over zeros); a company the user may not access is refused, not zeroed."""
from datetime import date

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

BS = 'ncollection.account.report.balance.sheet'
SERVICE = 'ncollection.report.service'


@tagged('post_install', '-at_install')
class TestReportCompanyContext(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_data_2 = cls.setup_other_company()
        cls.company_b = cls.company_data_2['company']
        cls.env.user.company_ids |= cls.company_b
        env_b = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company_b.id]))
        Account = env_b['account.account']
        cash = Account.create({'name': 'QA-B Cash', 'code': 'QAB100', 'account_type': 'asset_current'})
        capital = Account.create({'name': 'QA-B Capital', 'code': 'QAB300', 'account_type': 'equity'})
        move = env_b['account.move'].create({
            'move_type': 'entry', 'journal_id': cls.company_data_2['default_journal_misc'].id,
            'date': date(2026, 3, 1),
            'line_ids': [Command.create({'account_id': cash.id, 'debit': 777.0, 'credit': 0.0}),
                         Command.create({'account_id': capital.id, 'debit': 0.0, 'credit': 777.0})]})
        move.action_post()
        cls.filters = {'company_id': cls.company_b.id, 'date_from': '2026-01-01', 'date_to': '2026-12-31',
                       'target_move': 'posted', 'comparison_type': 'none'}

    def _env_on(self, company):
        return self.env(context=dict(self.env.context, allowed_company_ids=[company.id]))

    def _amount(self, payload, account_code):
        # labels read 'CODE Name': an account code is company-dependent in Odoo 19, so it is not looked up here
        return sum(r.get('current_amount') or 0.0 for r in payload['rows']
                   if r.get('account_id') and (r.get('label') or '').startswith(account_code))

    def test_an_authorized_company_not_ticked_shows_its_real_figures(self):
        env_a = self._env_on(self.env.company)            # the switcher shows company A only
        on_a = env_a[SERVICE].nc_report_run(BS, dict(self.filters))
        on_b = self._env_on(self.company_b)[SERVICE].nc_report_run(BS, dict(self.filters))
        self.assertAlmostEqual(self._amount(on_b, 'QAB100'), 777.0)
        self.assertAlmostEqual(self._amount(on_a, 'QAB100'), 777.0, 'never the company name over zeros')
        wizard = env_a[BS].browse(on_a['wizard']['id'])
        self.assertAlmostEqual(wizard._nc_in_own_company()._nc_totals()[0],
                               self._env_on(self.company_b)[BS].browse(on_b['wizard']['id'])._nc_totals()[0])
        self.assertIn('QA-B', str(wizard._nc_print_payload()), 'the PDF reads the same figures')

    def test_a_company_the_user_may_not_access_is_refused(self):
        outsider = self.env['res.users'].create({
            'name': 'qa_b_outsider', 'login': 'qa_b_outsider', 'password': 'Outsider-Pass-123!',
            'company_id': self.env.company.id, 'company_ids': [Command.set(self.env.company.ids)],
            'group_ids': [Command.set([self.env.ref('base.group_user').id,
                                       self.env.ref('account.group_account_readonly').id])]})
        with self.assertRaises(AccessError):
            self.env[SERVICE].with_user(outsider).nc_report_run(BS, dict(self.filters))
