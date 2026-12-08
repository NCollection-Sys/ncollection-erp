# -*- coding: utf-8 -*-
"""R01: optional hierarchical Chart of Accounts - classic by default, per company, real groups, nothing written."""
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCoaTree(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Group = cls.env['ncollection.account.group']
        cls.g_current = Group.create({'name': 'R01 Current Assets', 'company_id': cls.env.company.id})
        cls.g_cash = Group.create({'name': 'R01 Cash and Banks', 'parent_id': cls.g_current.id,
                                   'company_id': cls.env.company.id})
        cls.bank = cls.env['account.account'].create({'code': '101991', 'name': 'R01 Bank Misr',
                                                      'account_type': 'asset_cash', 'nc_group_id': cls.g_cash.id})

    def _find(self, nodes, key):
        for node in nodes:
            if node['key'] == key:
                return node, []
            found, path = self._find(node['children'], key)
            if found:
                return found, [node] + path
        return None, []

    def test_classic_is_the_default_and_the_choice_is_per_company(self):
        Appearance = self.env['ncollection.fin.appearance']
        self.assertEqual(Appearance.nc_coa_mode(), 'classic')
        Appearance._nc_for_company(self.env.company).coa_display_mode = 'tree'
        self.assertEqual(Appearance.nc_coa_mode(), 'tree')
        other = self.setup_other_company()['company']
        self.assertEqual(Appearance.with_company(other).nc_coa_mode(), 'classic')

    def test_tree_follows_the_real_group_chain_with_codes(self):
        tree = self.env['account.account'].nc_coa_tree()
        node, path = self._find(tree['roots'], 'acc:%s' % self.bank.id)
        self.assertTrue(node)
        self.assertEqual(node['code'], '101991')
        self.assertEqual([p['kind'] for p in path], ['category', 'group', 'group'])
        self.assertEqual([p['label'] for p in path[1:]], ['R01 Current Assets', 'R01 Cash and Banks'])
        self.assertEqual(path[0]['key'], 'cat:asset')
        self.assertEqual(path[1]['count'], 1)

    def test_every_account_appears_once_and_no_account_is_a_parent(self):
        tree = self.env['account.account'].nc_coa_tree()
        seen = []

        def walk(nodes):
            for node in nodes:
                if node['kind'] == 'account':
                    seen.append(node['res_id'])
                    self.assertFalse(node['children'])
                walk(node['children'])
        walk(tree['roots'])
        accounts = self.env['account.account'].search([('company_ids', 'in', self.env.company.ids)])
        self.assertEqual(sorted(seen), sorted(accounts.ids))
        self.assertEqual(tree['total'], len(accounts))

    def test_moving_an_account_changes_only_its_group(self):
        before = self.bank.read(['code', 'account_type', 'reconcile', 'currency_id'])[0]
        self.bank.nc_move_to_group(self.g_current.id)
        self.assertEqual(self.bank.nc_group_id, self.g_current)
        self.assertEqual(self.bank.read(['code', 'account_type', 'reconcile', 'currency_id'])[0], before)
        self.bank.nc_move_to_group(False)
        self.assertFalse(self.bank.nc_group_id)

    def test_the_tree_reads_and_writes_nothing_else(self):
        self.env.flush_all()
        self.env.cr.execute("SELECT count(*), coalesce(sum(balance), 0) FROM account_move_line")
        before = self.env.cr.fetchone()
        self.env['account.account'].nc_coa_tree()
        self.env.flush_all()
        self.env.cr.execute("SELECT count(*), coalesce(sum(balance), 0) FROM account_move_line")
        self.assertEqual(self.env.cr.fetchone(), before)


@tagged('post_install', '-at_install')
class TestCoaTreePresentation(TransactionCase):
    """N05: Tree mode hides the 1-9 code panel, fills the width and uses the theme (browser proof: six_evidence/n05)."""

    def test_tree_hides_the_search_panel_and_ships_its_theme(self):
        from odoo.tools import file_open
        with file_open('ncollection_account_core/static/src/account_group/account_list.js') as handle:
            js = handle.read()
        self.assertIn('searchPanel: false', js)
        self.assertIn('this.ncCoa.mode === "tree"', js)
        with file_open('ncollection_account_core/static/src/account_group/coa_tree.xml') as handle:
            self.assertNotIn('font-monospace', handle.read())
        assets = self.env['ir.qweb']._get_asset_bundle('web.assets_backend', css=True, js=False)
        self.assertTrue(any('coa_tree.scss' in (f.get('url') or f.get('filename') or '') for f in assets.files))
