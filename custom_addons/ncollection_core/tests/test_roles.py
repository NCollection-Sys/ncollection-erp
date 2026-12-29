# -*- coding: utf-8 -*-
"""Tenant role definitions: existence, chains, escalation audit (P1-T08).

WHAT THIS FILE ENFORCES, STATED ACCURATELY (#382). The escalation tests check a
role's transitive implied-group closure against MATRIX_ALLOWED_DIRECT below —
which is a copy of docs/ROLE_MATRIX.md §2, not the document itself. Nothing here
opens that file, and nothing can: tests run inside the odoo container, which
mounts only custom_addons/ and oca/.

The header of this file used to say "The escalation test enforces
docs/ROLE_MATRIX.md". It did not. It enforced a second copy of it, and the
document drifted during #347 with every test still green.

The missing edge — MATRIX_ALLOWED_DIRECT == the document — is now checked by
scripts/ci/check_role_matrix.py on the host, in CI's lint job and on pre-push.
So the chain is closed:

    ROLE_MATRIX.md  ==  MATRIX_ALLOWED_DIRECT   (check_role_matrix.py, host)
    MATRIX_ALLOWED_DIRECT  >=  the real group graph  (this file, in a database)

Keep the allowlist below in step with the document, or the host check fails.
"""

from odoo.tests import TransactionCase, tagged

from odoo.addons.ncollection_core.hooks import (
    ROLE_IMPLICATIONS,
    _sync_role_implications,
)

ROLE_XMLIDS = [
    'ncollection_core.group_role_employee',
    'ncollection_core.group_role_sales',
    'ncollection_core.group_role_warehouse',
    'ncollection_core.group_role_hr',
    'ncollection_core.group_role_accountant',
    'ncollection_core.group_role_manager',
    'ncollection_core.group_role_ceo',
    'ncollection_core.group_role_owner',
]

# ROLE_MATRIX.md §2, flattened: every group xml-id a role may transitively
# imply, beyond the NCollection role groups themselves and whatever the
# allowed targets themselves imply (Odoo core chains below base groups are
# trusted; we audit OUR outbound edges, not Odoo's internal ones).
MATRIX_ALLOWED_DIRECT = {
    'ncollection_core.group_role_employee': {'base.group_user'},
    'ncollection_core.group_role_sales': {
        'ncollection_core.group_role_employee',
        'sales_team.group_sale_salesman',
    },
    'ncollection_core.group_role_warehouse': {
        'ncollection_core.group_role_employee',
        'stock.group_stock_user',
    },
    'ncollection_core.group_role_hr': {
        'ncollection_core.group_role_employee',
        'hr.group_hr_user',
    },
    'ncollection_core.group_role_accountant': {
        'ncollection_core.group_role_employee',
        'account.group_account_user',
    },
    'ncollection_core.group_role_manager': {
        'ncollection_core.group_role_employee',
        'sales_team.group_sale_salesman_all_leads',
        'stock.group_stock_user',
        'hr.group_hr_user',
    },
    'ncollection_core.group_role_ceo': {
        'ncollection_core.group_role_manager',
        'account.group_account_readonly',
    },
    'ncollection_core.group_role_owner': {
        'ncollection_core.group_role_ceo',
        'ncollection_core.group_tenant_admin',
        'account.group_account_user',
        'purchase.group_purchase_manager',
        'stock.group_stock_manager',
        'ncollection_uae_einvoicing.group_einvoice_manager',
        'base.group_partner_manager',
        'mass_mailing.group_mass_mailing_user',
        'base.group_allow_export',
        'payroll.group_payroll_user',
        'product.group_product_manager',
        'sales_team.group_sale_manager',
        'account.group_account_manager',
        'account.group_validate_bank_account',
        'hr.group_hr_manager',
        'hr_holidays.group_hr_holidays_manager',
        'hr_attendance.group_hr_attendance_manager',
        'hr_expense.group_hr_expense_manager',
        'hr_recruitment.group_hr_recruitment_manager',
        'payroll.group_payroll_manager',
        'project.group_project_manager',
        'hr_timesheet.group_timesheet_manager',
        'ncollection_construction.group_admin',
        'ncollection_whatsapp.group_admin',
        'point_of_sale.group_pos_manager',
        'mrp.group_mrp_manager',
        'fleet.fleet_group_manager',
        'im_livechat.im_livechat_group_manager',
        'helpdesk_mgmt.group_helpdesk_manager',
        'spreadsheet_dashboard.group_dashboard_manager',
        'mail.group_mail_canned_response_admin',
        'maintenance.group_equipment_manager',
        'event.group_event_manager',
        'survey.group_survey_manager',
        'lunch.group_lunch_manager',
        'ncollection_approvals.group_approval_purchase_department',
        'ncollection_approvals.group_approval_purchase_finance',
    },
}


@tagged("post_install", "-at_install")
class TestTenantRoles(TransactionCase):

    def _xmlid_of(self, group):
        data = self.env['ir.model.data'].search([
            ('model', '=', 'res.groups'), ('res_id', '=', group.id),
        ], limit=1)
        return f"{data.module}.{data.name}" if data else f"?.{group.id}"

    # ---------------- existence & base chains ----------------

    def test_all_roles_importable(self):
        """All 8 groups exist after install — on ANY tenant module set."""
        for xmlid in ROLE_XMLIDS:
            self.assertTrue(
                self.env.ref(xmlid, raise_if_not_found=False),
                f"{xmlid} must exist after module install",
            )

    def test_employee_implies_internal_user(self):
        employee = self.env.ref('ncollection_core.group_role_employee')
        self.assertIn(self.env.ref('base.group_user'), employee.implied_ids)

    def test_owner_is_a_business_admin_not_a_platform_admin(self):
        # Option A: the Owner holds the tenant-scoped administration right, never the platform technical ones.
        owner = self.env.ref('ncollection_core.group_role_owner')
        closure = owner.all_implied_ids
        self.assertIn(self.env.ref('ncollection_core.group_tenant_admin'), closure)
        self.assertNotIn(self.env.ref('base.group_system'), closure)
        self.assertNotIn(self.env.ref('base.group_erp_manager'), closure)

    def test_only_owner_reaches_system(self):
        system = self.env.ref('base.group_system')
        for xmlid in ROLE_XMLIDS:
            if xmlid.endswith('group_role_owner'):
                continue
            role = self.env.ref(xmlid)
            closure = role.all_implied_ids
            self.assertNotIn(
                system, closure,
                f"{xmlid} must NOT reach base.group_system (ROLE_MATRIX §5)",
            )

    def test_role_hierarchy_chain(self):
        """Owner ⊃ CEO ⊃ Manager ⊃ Employee."""
        owner = self.env.ref('ncollection_core.group_role_owner')
        closure = owner.all_implied_ids
        for xmlid in ('group_role_ceo', 'group_role_manager', 'group_role_employee'):
            self.assertIn(self.env.ref(f'ncollection_core.{xmlid}'), closure)

    # ---------------- escalation audit ----------------

    def test_no_unexpected_escalation(self):
        """Each role's DIRECT implied set ⊆ ROLE_MATRIX allowlist.

        Direct edges are what this addon controls; Odoo-internal chains
        below allowed targets are Odoo's responsibility, not audited here.
        """
        for role_xmlid, allowed in MATRIX_ALLOWED_DIRECT.items():
            role = self.env.ref(role_xmlid)
            for implied in role.implied_ids:
                implied_xmlid = self._xmlid_of(implied)
                self.assertIn(
                    implied_xmlid, allowed,
                    f"{role_xmlid} implies {implied_xmlid} which is NOT in "
                    f"docs/ROLE_MATRIX.md — update the matrix in the same PR "
                    f"or remove the implication",
                )

    def test_hook_mapping_matches_matrix(self):
        """hooks.ROLE_IMPLICATIONS must stay inside the matrix allowlist."""
        for role_xmlid, targets in ROLE_IMPLICATIONS.items():
            allowed = MATRIX_ALLOWED_DIRECT[role_xmlid]
            for target in targets:
                self.assertIn(
                    target, allowed,
                    f"hooks.ROLE_IMPLICATIONS[{role_xmlid}] contains {target} "
                    f"not allowed by ROLE_MATRIX.md",
                )

    def test_the_owner_holds_the_top_level_of_every_application(self):
        """Owner decision 2026-12-29: full rights in every application the company has. An application (a privilege:
        Odoo's own division) whose top level the Owner lacks is a missing line of hooks.ROLE_IMPLICATIONS."""
        _sync_role_implications(self.env)
        held = self.env.ref('ncollection_core.group_role_owner').all_implied_ids
        forbidden = self.env['ncollection.role']._nc_forbidden_groups()
        technical = {'queue_job.group_queue_job_manager',            # background jobs: the platform's own tool
                     'auditlog.group_auditlog_manager'}              # nobody inside a company alters its audit log
        missing = []
        for privilege in self.env['res.groups.privilege'].search([]):
            levels = privilege.group_ids.filtered(
                lambda g: not (g | g.all_implied_ids) & forbidden and self._xmlid_of(g) not in technical
                and not self._xmlid_of(g).startswith(('ncollection_core.', '?.')))
            missing += [self._xmlid_of(group) for group in levels - held]
        self.assertFalse(missing, 'the Owner lacks: %s' % ', '.join(missing))

    # ---------------- runtime sync behaviour ----------------

    def test_sync_skips_absent_modules_gracefully(self):
        """Sync must never raise, whatever module set is installed."""
        result = _sync_role_implications(self.env)
        self.assertTrue(result, "sync must report per-role results")
        for role_xmlid, outcome in result.items():
            for target in outcome['linked']:
                self.assertTrue(self.env.ref(target, raise_if_not_found=False))
            for target in outcome['skipped']:
                self.assertFalse(self.env.ref(target, raise_if_not_found=False))

    def test_sync_idempotent(self):
        """Running sync twice yields identical implied sets."""
        _sync_role_implications(self.env)
        snapshot = {
            xmlid: set(self.env.ref(xmlid).implied_ids.ids) for xmlid in ROLE_XMLIDS
        }
        _sync_role_implications(self.env)
        after = {
            xmlid: set(self.env.ref(xmlid).implied_ids.ids) for xmlid in ROLE_XMLIDS
        }
        self.assertEqual(snapshot, after)

    def test_sync_links_installed_targets(self):
        """Every target whose group exists on this DB must end up linked."""
        result = _sync_role_implications(self.env)
        for role_xmlid, outcome in result.items():
            role = self.env.ref(role_xmlid)
            for target_xmlid in outcome['linked']:
                self.assertIn(
                    self.env.ref(target_xmlid), role.implied_ids,
                    f"{role_xmlid} must imply {target_xmlid} after sync",
                )
