# -*- coding: utf-8 -*-
"""Workspace Appearance page (P1-T16).

The Owner-facing branding page lives in ncollection_core (which owns the
Workspace Settings menu) and edits the res.company nc_* fields defined by
ncollection_branding. These tests assert the page is wired and Owner-gated,
and that the core -> branding dependency is in effect.
"""

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from ..models.settings_policy import company_field_section


@tagged("post_install", "-at_install")
class TestWorkspaceAppearance(TransactionCase):

    def test_appearance_menu_nested_and_owner_gated(self):
        menu = self.env.ref("ncollection_core.menu_workspace_appearance")
        root = self.env.ref("ncollection_core.menu_workspace_settings_root")
        # nested under the P1-T12 Workspace Settings root (the integration hook)
        # nested in the Settings app (its Company menu since the settings page became Odoo's own settings view)
        self.assertEqual(menu.parent_id, self.env.ref('ncollection_core.menu_ws_company'))
        self.assertEqual(menu.parent_id.parent_id, root)
        # Owner gating is inherited from the gated parent root menu
        owner = self.env.ref("ncollection_core.group_role_owner")
        self.assertIn(owner, root.group_ids,
                      "the settings root (parent of Appearance) must be Owner-gated")

    def test_appearance_action_opens_current_company(self):
        action = self.env.ref("ncollection_core.action_workspace_appearance")
        self.assertEqual(action.type, "ir.actions.server")
        self.assertEqual(action.model_id.model, "res.company")

    def test_appearance_view_exposes_branding_fields(self):
        view = self.env.ref("ncollection_core.view_workspace_appearance_form")
        self.assertEqual(view.model, "res.company")
        arch = str(view.arch)
        for fname in ("nc_bar_style", "nc_primary_color", "nc_secondary_color", "nc_bar_background", "nc_page_color",
                      "nc_accent_surfaces", "nc_login_background", "nc_stamp"):
            self.assertIn(fname, arch)
        self.assertIn('<widget name="nc_appearance"', arch)

    def test_every_look_field_belongs_to_the_appearance_section(self):
        """The delegation and the settings policy list the same fields, or a delegate's Save is refused."""
        delegated = self.env['res.company']._nc_tenant_admin_company_fields()
        for fname in ('nc_bar_style', 'nc_bar_background', 'nc_bar_height', 'nc_bar_shape', 'nc_bar_marker',
                      'nc_bar_menu', 'nc_page_color', 'nc_accent_surfaces', 'nc_show_key_figures'):
            self.assertIn(fname, delegated)
            self.assertEqual(company_field_section(fname), 'appearance')

    def _user(self, login, group):
        return self.env['res.users'].create({
            'name': login, 'login': login, 'group_ids': [(6, 0, [self.env.ref(group).id])],
            'company_id': self.env.company.id, 'company_ids': [(6, 0, [self.env.company.id])]})

    def test_the_owner_changes_the_look_and_an_ordinary_user_does_not(self):
        look = {'nc_bar_style': 'card', 'nc_bar_shape': 'rounded', 'nc_bar_background': '#0F766E',
                'nc_accent_surfaces': True}
        company = self.env.company
        company.with_user(self._user('look_owner', 'ncollection_core.group_role_owner')).write(look)
        self.assertEqual(company.nc_bar_style, 'card')
        with self.assertRaises(AccessError):
            company.with_user(self._user('look_user', 'base.group_user')).write({'nc_bar_style': 'white'})

    def test_the_key_figures_are_switched_off_for_the_company(self):
        owner = self._user('kf_owner', 'ncollection_core.group_role_owner')
        Data = self.env['ncollection.dashboard.data'].with_user(owner)
        kinds = [w['type'] for w in Data.get_dashboard_payload()['widgets']]
        self.env.company.with_user(owner).nc_show_key_figures = False
        payload = Data.get_dashboard_payload()
        self.assertFalse(payload['meta']['key_figures'])
        self.assertEqual([w['type'] for w in payload['widgets']], [k for k in kinds if k != 'kpi'])
        self.env.company.with_user(owner).nc_show_key_figures = True
        self.assertEqual([w['type'] for w in Data.get_dashboard_payload()['widgets']], kinds)
        self.assertIn('nc_show_key_figures', self.env.ref('ncollection_core.view_workspace_appearance_form').arch)

    def test_core_depends_on_branding(self):
        """The dependency edge that lets core reference branding's fields."""
        core = self.env["ir.module.module"].search([("name", "=", "ncollection_core")])
        dep_names = core.dependencies_id.mapped("name")
        self.assertIn("ncollection_branding", dep_names)
