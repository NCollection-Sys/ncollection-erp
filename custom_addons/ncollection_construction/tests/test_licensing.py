# -*- coding: utf-8 -*-
"""The application is sold on its own: a tenant whose plan leaves it out has no tile, no menu and no data, whatever is
installed; one whose plan names it has all of them; a workspace with no plan at all is not touched."""
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, tagged

from .common import M, ConstructionCommon

MODULE = 'ncollection_construction'


@tagged('post_install', '-at_install', 'nc_construction')
class TestLicensing(ConstructionCommon):

    def plan(self, allowed):
        Config = self.env['ncollection.workspace.config']
        Config.search([]).unlink()
        if allowed is not None:
            Config.create({'allowed_module_names': allowed})
        self.env.registry.clear_cache()

    def tiles(self, role='manager'):
        self.env.registry.clear_cache()
        apps = self.env['ir.ui.menu'].with_user(self.users[role]).nc_tenant_apps()
        return [a['xmlid'] for a in apps if a['xmlid'].startswith(MODULE)]

    def test_one_tile(self):
        self.plan(None)
        self.assertEqual(self.tiles(), ['%s.menu_root' % MODULE])
        self.plan('%s,crm' % MODULE)
        self.assertEqual(self.tiles(), ['%s.menu_root' % MODULE])
        self.assertTrue(self.env[M % 'contract'].with_user(self.users['manager']).has_access('read'))

    def test_left_out_of_the_plan(self):
        contract = self._make_contract([('A', 1, 1)])
        self.plan('account,project,sale,stock,purchase,ncollection_ai,'
                  'ncollection_whatsapp')  # the other applications sold on their own
        self.assertEqual(self.tiles(), [])
        user = self.users['manager']
        blocked = self.env['ir.ui.menu']._ncollection_blocked_models_cached()
        ours = {m for m in self.env if m.startswith('ncollection.construction.') and not self.env[m]._abstract}
        self.assertFalse(ours - blocked)
        self.assertFalse([m for m in blocked if m.startswith('ncollection.') and m not in ours
                          and 'construction' not in m
                          and 'payroll' not in m and 'cheque' not in m], 'no other module is blocked with it')
        with self.assertRaises(AccessError):
            contract.with_user(user).read(['title'])
        with self.assertRaises(AccessError):
            self.env[M % 'report'].with_user(user).run('progress', {})
        self.assertTrue(self.env['project.project'].with_user(user).has_access('read'),
                        'Project itself is in this plan')
        self.assertNotIn(MODULE, self.env['ir.ui.menu']._ncollection_blocked_module_names())
        self.plan('account,project,%s' % MODULE)
        self.assertEqual(contract.with_user(user).title, 'NC owner works', 'the data was kept')


@tagged('post_install', '-at_install', 'nc_construction')
class TestSuspension(ConstructionCommon, HttpCase):

    def test_suspended_then_active_again(self):
        """The platform's own suspension page closes the application; nothing is deleted while it is closed."""
        contract = self._make_contract([('A', 5, 10)])
        manager = self.users['manager']
        manager.password = manager.login
        Config = self.env['ncollection.workspace.config']
        config = Config.sudo().search([], limit=1) or Config.sudo().create({})
        self.authenticate(manager.login, manager.login)
        for status, closed in (('active', False), ('suspended', True), ('expired', True), ('active', False)):
            config.subscription_status = status
            self.env.flush_all()
            self.env.registry.clear_cache()
            answer = self.url_open('/odoo')
            self.assertEqual('o_web_client' not in answer.text, closed, status)
        self.assertEqual((contract.with_user(manager).title, len(contract.boq_id.line_ids)), ('NC owner works', 1))
