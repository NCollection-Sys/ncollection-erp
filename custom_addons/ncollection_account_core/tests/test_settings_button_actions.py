# -*- coding: utf-8 -*-
"""Requirement 07: the "Edit Accounting Defaults" button of Settings > Accounting runs for the delegated Owner.

Root cause of "You don't have enough access rights to run this action.": the button calls a CODE server action with
no group. Odoo then requires WRITE on the action's model (res.company) AND on the record named by ``active_id`` - and
a button sends the Settings wizard's own id as ``active_id``, read as a res.company id. A delegated Owner (no
base.group_system since Option A) is refused although the screen itself is theirs. The navigation actions now carry
base.group_user; the screens they open keep their own checks (policy, ACL, record rules), proven below.
"""
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

NAV_ACTIONS = (
    'ncollection_account_core.action_nc_accounting_defaults',
    'ncollection_core.action_workspace_company',
    'ncollection_core.action_workspace_appearance',
)


@tagged('post_install', '-at_install')
class TestSettingsButtonActions(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        common = {'company_id': company.id, 'company_ids': [(6, 0, company.ids)]}
        cls.owner = new_test_user(
            cls.env, login='sba_owner',
            groups='base.group_user,ncollection_core.group_role_owner,account.group_account_user', **common)
        cls.clerk = new_test_user(cls.env, login='sba_clerk', groups='base.group_user,account.group_account_invoice',
                                  **common)
        config = cls.env['ncollection.workspace.config'].search([], limit=1)
        if config:
            config.sudo().settings_policy = False

    def _run_from_settings(self, user, xmlid):
        """Exactly what the web client sends for a type="action" button on the Settings form."""
        wizard = self.env['ncollection.business.settings'].with_user(user).create({})
        action = self.env.ref(xmlid).with_user(user).with_context(
            active_model='ncollection.business.settings', active_id=wizard.id + 1000, active_ids=[wizard.id + 1000])
        return action.run()

    def test_owner_is_not_refused_by_the_settings_buttons(self):
        self.assertFalse(self.owner.has_group('base.group_system'))
        for xmlid in NAV_ACTIONS:
            with self.subTest(action=xmlid):
                result = self._run_from_settings(self.owner, xmlid)
                self.assertEqual(result['type'], 'ir.actions.act_window')

    def test_owner_opens_and_saves_accounting_defaults(self):
        result = self._run_from_settings(self.owner, 'ncollection_account_core.action_nc_accounting_defaults')
        self.assertEqual(result['res_id'], self.env.company.id)
        income = self.company_data['default_account_revenue']
        self.env.company.with_user(self.owner).write({'income_account_id': income.id})
        self.assertEqual(self.env.company.income_account_id, income)

    def test_clerk_is_still_refused_by_the_screen_itself(self):
        with self.assertRaises(AccessError):
            self._run_from_settings(self.clerk, 'ncollection_account_core.action_nc_accounting_defaults')
        with self.assertRaises(AccessError):
            self.env.company.with_user(self.clerk).write({'income_account_id': False})
