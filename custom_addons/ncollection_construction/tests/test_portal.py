# -*- coding: utf-8 -*-
"""The portal of a contract: only the people it names, only what it shares, and nothing else of the company."""
import re

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, new_test_user, tagged

from .common import M, ConstructionCommon


@tagged('post_install', '-at_install', 'nc_construction')
class TestPortal(ConstructionCommon, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.guest = new_test_user(cls.env, login='nc_portal_guest', groups='base.group_portal')
        cls.other = new_test_user(cls.env, login='nc_portal_other', groups='base.group_portal')

    def share(self, contract, **values):
        contract.sudo().write({'portal_partner_ids': [Command.set(self.guest.partner_id.ids)], **values})
        return '/my/construction/%d' % contract.id

    def login(self, user):
        self.authenticate(user.login, user.login)

    def send(self, url, page, **data):
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        return self.url_open(url, data={'csrf_token': token, **data})

    def test_only_the_named(self):
        contract = self._make_contract([('A', 100, 1234.5)], tax_ids=False)
        self.measure(contract, 60)
        certificate = self.certify(contract, 60)
        url = self.share(contract)
        self.login(self.guest)
        self.assertIn(contract.name, self.url_open('/my/construction').text)
        page = self.url_open(url).text
        self.assertIn('1,234.50', page.replace('123,450.00', '1,234.50'))
        self.assertIn(certificate.name, page)
        pdf = '%s/certificate/%d/pdf' % (url, certificate.id)
        printed = self.url_open(pdf)        # the test server answers with the page the PDF is made of
        self.assertEqual((printed.status_code, printed.headers['Content-Type']), (200, 'application/pdf'))
        self.assertIn(certificate.name, printed.text)
        self.assertIn('74,070.00', printed.text)
        contract.sudo().portal_prices = False
        self.assertNotIn('74,070.00', self.url_open(pdf).text)
        for model in ('contract', 'certificate', 'measurement', 'boq', 'boq.item'):
            with self.assertRaises(AccessError):
                self.env[M % model].with_user(self.guest).search([])
        self.login(self.other)
        self.assertNotIn(contract.name, self.url_open('/my/construction').text)
        self.assertEqual((self.url_open(url).status_code, self.url_open(pdf).status_code), (404, 404))
        self.authenticate(None, None)
        self.assertIn('/web/login', self.url_open(url).url)

    def test_another_contract_document(self):
        mine = self._make_contract([('A', 100, 10)], tax_ids=False)
        theirs = self._make_contract([('A', 100, 10)], tax_ids=False)
        self.measure(theirs, 60)
        certificate = self.certify(theirs, 60)
        url = self.share(mine)
        self.login(self.guest)
        self.assertEqual(self.url_open('%s/certificate/%d/pdf' % (url, certificate.id)).status_code, 404)

    def test_quantities_only(self):
        contract = self._make_contract([('A', 100, 77.25)], tax_ids=False)
        self.measure(contract, 60)
        certificate = self.certify(contract, 60)
        url = self.share(contract, portal_prices=False)
        self.login(self.guest)
        page = self.url_open(url).text
        for figure in ('77.25', '7,725', '4,635'):
            self.assertNotIn(figure, page)
        payload = certificate.sudo().with_context(nc_hide_prices=True)._construction_payload()
        self.assertFalse(payload['totals'] or payload['words'])
        self.assertNotIn('money', [c['type'] for s in payload['sections'] for c in s['columns']])
        self.assertNotIn('4,635', str(payload['meta']))

    def test_send_a_measurement(self):
        contract = self._make_contract([('A', 100, 10), ('B', 10, 5)], tax_ids=False)
        url, item = self.share(contract), self.item(contract)
        self.login(self.guest)
        page = self.url_open(url).text
        self.assertEqual(self.url_open(url + '/measurement', data={'qty_%d' % item.id: '5'}).status_code, 400,
                         'no token, no measurement')
        for wrong in ('-5', 'nan', '1e999', 'abc', '101', ''):
            self.send(url + '/measurement', page, **{'qty_%d' % item.id: wrong})
            self.assertFalse(self.env[M % 'measurement'].search([('contract_id', '=', contract.id)]), wrong)
        self.send(url + '/measurement', page, **{'qty_%d' % item.id: '12.5', 'note': 'First floor'})
        sheet = self.env[M % 'measurement'].search([('contract_id', '=', contract.id)])
        self.assertEqual((sheet.state, sheet.from_portal, sheet.line_ids.quantity, sheet.submitted_by_id),
                         ('submitted', True, 12.5, self.guest))
        self.send(url + '/measurement', page, **{'qty_%d' % item.id: '1'})
        self.assertEqual(self.env[M % 'measurement'].search_count([('contract_id', '=', contract.id)]), 1)
        sheet.with_user(self.users['project_manager']).action_approve()
        self.assertEqual(item.accepted_qty, 12.5)

    def test_commas(self):
        contract = self._make_contract([('A', 5000, 10), ('B', 10, 5)], tax_ids=False)
        url = self.share(contract)
        self.login(self.guest)
        self.send(url + '/measurement', self.url_open(url).text, **{
            'qty_%d' % self.item(contract).id: '1,800', 'qty_%d' % self.item(contract, 'B').id: '1,5'})
        sheet = self.env[M % 'measurement'].search([('contract_id', '=', contract.id)])
        self.assertEqual(sheet.line_ids.mapped('quantity'), [1800, 1.5])

    def test_a_foreign_item_is_ignored(self):
        mine = self._make_contract([('A', 100, 10)], tax_ids=False)
        theirs = self._make_contract([('A', 100, 10)], tax_ids=False)
        url = self.share(mine)
        self.login(self.guest)
        self.send(url + '/measurement', self.url_open(url).text, **{'qty_%d' % self.item(theirs).id: '5'})
        self.assertFalse(self.env[M % 'measurement'].search([('contract_id', 'in', (mine + theirs).ids)]))

    def test_a_subcontractor(self):
        """His work is measured on the owner's contract. He sees his own quantities, never that contract."""
        owner = self._make_contract([('A', 100, 987.65)], tax_ids=False)
        sub = self._make_contract([('S', 40, 25, 0, self.item(owner))], 'subcontract', owner_contract_id=owner.id,
                                  tax_ids=False)
        url, share = self.share(sub), self.item(sub, 'S')
        self.login(self.guest)
        self.send(url + '/measurement', self.url_open(url).text, **{'qty_%d' % share.id: '15'})
        sheet = self.env[M % 'measurement'].search([('contract_id', '=', owner.id)])
        self.assertEqual((sheet.subcontract_id, sheet.line_ids.item_id), (sub, self.item(owner)))
        sheet.with_user(self.users['project_manager']).action_approve()
        page = self.url_open(url).text
        self.assertIn(sheet.name, page)
        self.assertNotIn(owner.name, page)
        self.assertNotIn('987.65', page)
        self.assertEqual(self.url_open('%s/measurement/%d/pdf' % (url, sheet.id)).status_code, 404)

    def test_ask_for_a_variation(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False)
        url = self.share(contract)
        self.login(self.guest)
        page = self.url_open(url).text
        for field in ('name="title"', 'name="reason"'):
            self.assertIn(field, page)
        self.send(url + '/variation', page, title='A wall', reason='<script>alert(1)</script>')
        found = contract.variation_ids
        self.assertEqual((found.state, found.from_portal, found.title), ('draft', True, 'A wall'))
        self.assertNotIn('<script>alert(1)', self.url_open(url).text)
        contract.sudo().portal_requests = False
        self.assertEqual(self.send(url + '/variation', page, title='B', reason='B').status_code, 404)
        self.assertEqual(len(contract.variation_ids), 1)

    def test_out_of_the_plan(self):
        contract = self._make_contract([('A', 100, 10)], tax_ids=False)
        url = self.share(contract)
        Config = self.env['ncollection.workspace.config']
        Config.search([]).unlink()
        Config.create({'allowed_module_names': 'account,project,sale'})
        self.env.registry.clear_cache()
        self.login(self.guest)
        self.assertEqual(self.url_open(url).status_code, 404)
