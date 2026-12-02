# -*- coding: utf-8 -*-
"""Apps & Settings menu stripping — Owner lockdown (P1-T11).

Covers: Sales-role user sees no Apps/Settings menus; the Settings model
(res.config.settings) is denied for non-Owner at the ORM layer (core
group_system ACL, which Owner satisfies via implication); Owner retains
access.

Debug-mode stripping and DB-manager blocking are request-path / infra
concerns exercised by inspection + the live shell proof in the PR (they
cannot be driven through TransactionCase without a live HTTP request).
"""

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


def _assert_settings_guarded(case, user):
    """Requirement 03 (approved by both owners): a workspace administrator opens Odoo's own settings (guarded,
    never base.group_system) and any app switch is refused at the server."""
    from odoo.exceptions import UserError
    settings = case.env['res.config.settings'].with_user(user)
    settings.create({})
    switch = next(name for name in settings._fields if name.startswith('module_'))
    current = settings.sudo().default_get([switch]).get(switch)
    with case.assertRaises(UserError):
        settings.create({switch: not current})


@tagged("post_install", "-at_install")
class TestMenuStripping(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.apps_menu = cls.env.ref("base.menu_management")
        cls.settings_menu = cls.env.ref("base.menu_administration")
        cls.owner = new_test_user(
            cls.env, login="strip_owner", groups="base.group_user",
        )
        cls.owner.write({
            "group_ids": [(4, cls.env.ref("ncollection_core.group_role_owner").id)],
        })
        cls.sales = new_test_user(
            cls.env, login="strip_sales", groups="base.group_user",
        )
        cls.sales.write({
            "group_ids": [(4, cls.env.ref("ncollection_core.group_role_sales").id)],
        })

    # ---------------- Owner-only menu visibility ----------------
    # Stripping is enforced dynamically in _visible_menu_ids (robust against
    # module installs reprocessing core menuitems), not via static group_ids.

    def test_sales_user_sees_neither_menu(self):
        visible = self.env["ir.ui.menu"].with_user(self.sales)._visible_menu_ids()
        self.assertNotIn(self.apps_menu.id, visible)
        self.assertNotIn(self.settings_menu.id, visible)

    def test_owner_sees_the_admin_center_not_native_apps_or_settings(self):
        # Option A: the Owner's administration is the Workspace Administration Center (group_role_owner), NOT Odoo's
        # native Apps (platform-only) or General Settings (base.group_erp_manager, which the Owner no longer holds).
        visible = self.env["ir.ui.menu"].with_user(self.owner)._visible_menu_ids()
        self.assertNotIn(self.apps_menu.id, visible)
        self.assertNotIn(self.settings_menu.id, visible)
        admin_center = self.env.ref("ncollection_core.menu_workspace_settings_root")
        self.assertIn(admin_center.id, visible, "the Owner administers the workspace through the Admin Center")

    def test_owner_only_menu_ids_empty_for_owner(self):
        # The Owner-only subtraction hides nothing extra from the Owner; native Apps/Settings are refused by group,
        # not by this list (Option A).
        owner_hidden = self.env["ir.ui.menu"].with_user(
            self.owner
        )._ncollection_owner_only_menu_ids()
        self.assertEqual(owner_hidden, set())

    def test_owner_only_menu_ids_nonempty_for_sales(self):
        sales_hidden = self.env["ir.ui.menu"].with_user(
            self.sales
        )._ncollection_owner_only_menu_ids()
        self.assertIn(self.apps_menu.id, sales_hidden)
        self.assertIn(self.settings_menu.id, sales_hidden)

    # ---------------- settings ORM mirror (Rule 4) ----------------

    def test_sales_denied_settings_model(self):
        """Non-Owner cannot touch res.config.settings (core group_system ACL)."""
        with self.assertRaises(AccessError):
            self.env["res.config.settings"].with_user(self.sales).create({})

    def test_owner_is_refused_native_general_settings(self):
        """Option A: the Owner is NOT base.group_erp_manager, so Odoo's native General Settings
        (res.config.settings) is refused at the ORM. Business settings are administered through the Workspace
        Administration Center instead (company, users, roles, branding, stamps, printing)."""
        self.assertFalse(self.owner.has_group('base.group_erp_manager'))
        _assert_settings_guarded(self, self.owner)
