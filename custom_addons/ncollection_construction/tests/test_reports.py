# -*- coding: utf-8 -*-
import io
import json

import openpyxl

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestReports(ConstructionCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for user in cls.team:
            user.password = user.login
            user.group_ids += cls.env.ref('base.group_allow_export')

    def fill(self):
        contract = self._make_contract([('A', 100, 100, 70), ('B', 10, 5, 3)], tax_ids=False, retention_percent=5,
                                       title='=HYPERLINK("http://x")')
        sub = self._make_contract([('A', 100, 25, 0, self.item(contract))], 'subcontract',
                                  owner_contract_id=contract.id, tax_ids=False)
        self.measure(contract, 50, subcontract=sub)
        self.invoice(self.certify(contract, 30))
        self.invoice(self.certify(sub, 40), pay=True)
        self.env[M % 'budget'].create({'contract_id': contract.id}).action_from_estimate()
        return contract, sub

    def run_report(self, kind, role='admin', **filters):
        return self.env[M % 'report'].with_user(self.users[role]).run(kind, filters)

    def test_every_report(self):
        self.fill()
        for kind in self.env[M % 'report']._catalogue():
            for lang in ('en_US',):
                data = self.run_report(kind)
                json.dumps(data, default=str)
                for row in data['rows']:
                    self.assertEqual(len(row['cells']), len(data['columns']), kind)
                book = openpyxl.load_workbook(io.BytesIO(self.env[M % 'workbook']._report(data)))
                self.assertGreater(book.worksheets[0].max_row, 1, '%s %s' % (kind, lang))

    def test_figures(self):
        self.fill()
        self.assertEqual(sorted(r['cells'][4] for r in self.run_report('contracts')['rows']), [2500, 10050])
        cert = sorted(self.run_report('certificates')['rows'], key=lambda r: -r['cells'][4])
        self.assertEqual([(r['cells'][4], r['cells'][5], r['cells'][6], r['cells'][7]) for r in cert],
                         [(3000, 2850, 0, 2850), (1000, 1000, 1000, 0)])
        cost = self.run_report('costs')
        self.assertEqual(sum(r['cells'][4] for r in cost['rows']), 1000)
        lines = self.run_report('cost_lines')
        self.assertEqual(sum(t['cells'][i] or 0 for t in lines['totals'] for i,
                             c in enumerate(lines['columns']) if c['type'] == 'money'), 1000)
        profit = self.run_report('profitability')['rows'][0]['cells']
        self.assertEqual((profit[2], profit[3], profit[4]), (3000, 1000, 2000))
        parties = self.run_report('parties')['rows'][0]['cells']
        self.assertEqual((parties[4], parties[6], parties[8], parties[9]), (30, 40, 3000, 1000))
        self.assertEqual(self.run_report('costs', date_to='2026-01-31')['rows'], [])

    def test_two_currencies_are_not_added(self):
        self.fill()
        eur = self.env['res.currency'].with_context(active_test=False).search([('name', '=', 'GBP')])
        eur.active = True
        self._make_contract([('A', 1, 7)], currency_id=eur.id, title='GBP')
        data = self.run_report('contracts')
        # one total per currency, and what is owed to us apart from what we owe
        self.assertEqual(sorted((data['currencies'][t['currency']]['name'], t['cells'][4]) for t in data['totals']),
                         sorted([(self.company.currency_id.name, 10050), (self.company.currency_id.name, 2500),
                                 ('GBP', 7)]))

    def test_roles(self):
        self.fill()
        for role, refused in (('reader', 'contracts'), ('surveyor', 'costs'), ('site_engineer', 'certificates'),
                              ('procurement', 'cost_lines')):
            with self.assertRaises(AccessError):
                self.run_report(refused, role)
        for role in ('reader', 'procurement', 'surveyor'):
            for entry in self.env[M % 'report'].with_user(self.users[role]).catalogue():
                self.run_report(entry['kind'], role)
        hidden = self._make_project('Hidden', nc_member_ids=[Command.clear()], user_id=self.users['manager'].id)
        rows = self.run_report('progress', 'reader', project_ids=[hidden.id, self.project.id])['rows']
        self.assertEqual([r['open']['id'] for r in rows], [self.project.id])

    def test_files(self):
        contract, _sub = self.fill()
        url = '/ncollection/construction/document/%s/%s/xlsx' % (contract._name, contract.id)
        self.authenticate('nc_constr_surveyor', 'nc_constr_surveyor')
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        cells = [c for row in openpyxl.load_workbook(io.BytesIO(response.content)).worksheets[0].iter_rows()
                 for c in row if c.value]
        self.assertFalse([c for c in cells if c.data_type == 'f'], 'text never becomes a formula')
        self.assertEqual(self.url_open('/ncollection/construction/document/res.partner/1/xlsx').status_code, 404)
        self.assertEqual(self.url_open('/ncollection/construction/report/costs/xlsx').status_code, 403)
        self.assertEqual(self.url_open('/ncollection/construction/report/contracts/xlsx?filters=%7B').status_code, 404)
        self.assertEqual(self.url_open('/ncollection/construction/report/contracts/xlsx?filters=%7B%7D').status_code,
                         200)
        self.assertEqual(self.url_open('/ncollection/construction/import/template/boq').status_code, 200)
        self.authenticate('nc_constr_site_engineer', 'nc_constr_site_engineer')
        self.assertEqual(self.url_open(url).status_code, 403, 'the prices of a contract are not for this role')
        self.users['surveyor'].group_ids -= self.env.ref('base.group_allow_export')
        self.authenticate('nc_constr_surveyor', 'nc_constr_surveyor')
        self.assertEqual(self.url_open(url).status_code, 403)

    def test_prints(self):
        """Every document renders, in both directions."""
        contract, _sub = self.fill()
        records = [contract, contract.boq_id, contract.certificate_ids,
                   contract.measurement_ids if 'measurement_ids' in contract._fields
                   else self.env[M % 'measurement'].search([], limit=1)]
        records += [self.env[M % 'budget'].search([], limit=1)]
        for lang in ('en_US', 'ar_001'):
            self.env['res.lang']._activate_lang(lang)
            for record in records:
                report = record[:1].with_context(lang=lang)._nc_print_report()
                html = report.with_context(lang=lang)._render_qweb_html(report.report_name, record[:1].ids)[0].decode()
                self.assertIn(record[:1].display_name.split(' ')[0], html)
                self.assertEqual('dir="rtl"' in html or "o_rtl" in html or 'direction: rtl' in html, lang == 'ar_001',
                                 record._name)
