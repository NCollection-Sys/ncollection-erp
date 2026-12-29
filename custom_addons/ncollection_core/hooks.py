# -*- coding: utf-8 -*-
"""Runtime linking of cross-module role implications (P1-T08).

Why not plain XML ``implied_ids``: provisioning installs ONLY the plan's
modules (ARCHITECTURE_SECURITY §4, Ring 3), so groups like
``sales_team.group_sale_salesman`` may not exist on a given tenant DB and a
hard XML reference would break module installation. This helper resolves
target groups by XML-ID at runtime, links what exists, and silently skips
what doesn't.

Contract: re-run ``_sync_role_implications`` after any module
install/upgrade on the tenant (wired through provisioning P2-T01 and config
sync P2-T03). Idempotent — safe to call any number of times.

The authoritative human-readable matrix lives in docs/ROLE_MATRIX.md; the
mapping below and that document MUST change together. That is enforced by
scripts/ci/check_role_matrix.py, which runs in CI's lint job and on pre-push.

This sentence used to end "(enforced by the transitive-closure test in
tests/test_roles.py)" and that was FALSE for as long as it stood: those tests
compare this mapping against MATRIX_ALLOWED_DIRECT, a dict in the test file
itself, and never open the document. The document could drift indefinitely
while the suite stayed green — and during #347 it did. The check could not live
in an Odoo test because the container mounts only custom_addons/ and oca/, so
docs/ is unreachable from inside it (#382).
"""

import logging

_logger = logging.getLogger(__name__)

# role xml-id -> cross-module group xml-ids to imply (only linked when the
# target group's module is installed on this database).
ROLE_IMPLICATIONS = {
    'ncollection_core.group_role_sales': [
        'sales_team.group_sale_salesman',
    ],
    'ncollection_core.group_role_warehouse': [
        'stock.group_stock_user',
    ],
    'ncollection_core.group_role_hr': [
        'hr.group_hr_user',
    ],
    'ncollection_core.group_role_accountant': [
        'account.group_account_user',
    ],
    'ncollection_core.group_role_manager': [
        # Department-level: all-documents visibility in operational modules.
        'sales_team.group_sale_salesman_all_leads',
        'stock.group_stock_user',
        'hr.group_hr_user',
    ],
    'ncollection_core.group_role_ceo': [
        # Financials strictly READ-ONLY at executive level.
        'account.group_account_readonly',
    ],
    'ncollection_core.group_role_owner': [
        # Owner overrides CEO's read-only with full accounting access.
        'account.group_account_user',
        # Full workspace control (D10): Purchase and Inventory administration. Owner already holds
        # account_user + group_tenant_admin, so these add no accounting right it lacks. NOT given to
        # Manager/CEO: a purchase user may write VENDOR BILLS (account.move, record-rule limited), which
        # would give Manager a financial write (D5) and CEO a write where D2 says read-only.
        'purchase.group_purchase_manager',
        'stock.group_stock_manager',
        # UAE e-invoicing configuration (provider, write-only credentials, maps): the Owner of an entitled workspace.
        'ncollection_uae_einvoicing.group_einvoice_manager',
        # Contacts: Odoo's own "Contact Creation" group is the ONLY holder of res.partner unlink (base CSV); without
        # it the Owner saw no Delete in Contacts. Odoo's own delete safeguards (posted entries, payments, FK RESTRICT)
        # still refuse unsafe deletions. Not base.group_system / erp_manager.
        'base.group_partner_manager',
        # Email Marketing: Odoo's one marketing group (mailings, lists, contacts, blacklist, templates). Before
        # Option A the Owner had it through base.group_system; without it the whole app was refused. Sending stays
        # Odoo's queue.
        'mass_mailing.group_mass_mailing_user',
        # REQ-001: Odoo's own Export right. The Owner had it only through Platform Admin -> Enter Company (the proxy
        # holds base.group_system, which list_controller.js treats as export-enabled), never on a direct login, so
        # Export was missing from every Actions menu. The ORM guard (models/export_permission.py) and the
        # /web/export guard (controllers/export_guard.py) read this same group; record rules and allowed_company_ids
        # still bound what an export can read. Narrower roles keep it only through a Module Permission Profile.
        'base.group_allow_export',
        # REQ-007: Payroll of an entitled workspace (Al Andalus, 2026-12-21). OCA payroll gives its manager group to
        # uid 2 only (base.user_admin in its data), so a SECOND Owner of the same workspace had no Payroll at all.
        # The Manager level below implies it; the line stays for the databases that already hold the link.
        # Linked only where payroll is installed (skipped otherwise, on every registry load). Employees, Managers,
        # CEO and Accountants get nothing from this: payroll stays with the Owner and whom a profile grants it to.
        'payroll.group_payroll_user',
        # REQ-001 audit: Odoo gives "Products / Create" to uid 2 and to base.group_system only, so with Option A every
        # ADDITIONAL Owner administered Purchase and Inventory but could not create a product.
        'product.group_product_manager',
        # Owner decision 2026-12-29 (replaces 2026-12-22): every company starts with FULL rights in every application it
        # has, so every Owner holds the top level of each one. Never a technical or platform group
        # (role.FORBIDDEN_GROUPS). An application added to the plans later adds its line here;
        # tests/test_roles.py::test_the_owner_holds_the_top_level_of_every_application fails until it does.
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
    ],
}


# THE SCHEDULER'S READ ACCESS (#347), as explicit per-model ACL rows rather
# than group implications.
#
# The first attempt granted group_cron_service the app-user groups
# (sales_team.group_sale_salesman_all_leads, stock.group_stock_user,
# hr.group_hr_user) under a comment saying "READ grants only". A reviewer
# checked that against Odoo's shipped CSVs and it was FALSE: those groups carry
# write/create on sale.order and crm.lead, and UNLINK on stock lots, packages
# and hr.employee. A non-interactive scheduler held the delete rights of three
# entire apps behind a comment asserting the opposite.
#
# These are the five models the detectors actually read — nothing else — and
# each row is read-only (1,0,0,0). Same discipline as group_config_sync, which
# is scoped to one model's writes and says so truthfully.
#
# Created in code, not in ir.model.access.csv, because a CSV row cannot be
# conditional: it references model_<module>_<model>, and a tenant without `hr`
# or `stock` would fail to install on a missing xmlid. This mirrors why
# ROLE_IMPLICATIONS exists.
SCHEDULER_READ_MODELS = (
    'sale.order',
    'account.move',
    'hr.attendance',
    'stock.quant',
    'stock.warehouse.orderpoint',
)


def _sync_scheduler_read_access(env):
    """Grant group_cron_service read-only ACLs on the detector models present.

    Idempotent, and skips silently for models this database does not have.
    Returns {'granted': [...], 'skipped': [...]} so tests can assert on it.
    """
    group = env.ref('ncollection_core.group_cron_service',
                    raise_if_not_found=False)
    if not group:
        return {'granted': [], 'skipped': list(SCHEDULER_READ_MODELS)}

    Access = env['ir.model.access'].sudo()
    granted, skipped = [], []
    for model_name in SCHEDULER_READ_MODELS:
        model = env['ir.model'].sudo().search(
            [('model', '=', model_name)], limit=1)
        if not model:
            skipped.append(model_name)      # module not installed here
            continue
        existing = Access.search([
            ('model_id', '=', model.id), ('group_id', '=', group.id)], limit=1)
        values = {
            'name': 'ncollection.scheduler.read.%s' % model_name,
            'model_id': model.id,
            'group_id': group.id,
            'perm_read': True,
            'perm_write': False,
            'perm_create': False,
            'perm_unlink': False,
        }
        if existing:
            existing.write(values)
        else:
            Access.create(values)
        granted.append(model_name)
    _logger.info("#347 scheduler read access: granted=%s skipped=%s",
                 granted, skipped)
    return {'granted': granted, 'skipped': skipped}


# a target that is safe only together with an NCollection module: OCA's Payroll Officer implies HR administration, and
# only ncollection_payroll takes that away
_IMPLICATION_NEEDS = {'payroll.group_payroll_user': 'ncollection_payroll',
                      'payroll.group_payroll_manager': 'ncollection_payroll'}


def _sync_role_implications(env):
    """Link cross-module implied_ids for whatever target groups exist.

    Returns a dict {role_xmlid: {'linked': [...], 'skipped': [...]}} so
    callers (and tests) can assert exactly what happened.
    """
    result = {}
    for role_xmlid, target_xmlids in ROLE_IMPLICATIONS.items():
        role = env.ref(role_xmlid, raise_if_not_found=False)
        if not role:  # role data not loaded yet — nothing to do
            _logger.warning("Role %s not found; skipping its implications", role_xmlid)
            continue
        linked, skipped = [], []
        for target_xmlid in target_xmlids:
            target = env.ref(target_xmlid, raise_if_not_found=False)
            needs = _IMPLICATION_NEEDS.get(target_xmlid)
            if not target or (needs and not env['ir.module.module'].sudo().search_count(
                    [('name', '=', needs), ('state', 'in', ('installed', 'to upgrade'))])):
                skipped.append(target_xmlid)
                continue
            if target not in role.implied_ids:
                role.write({'implied_ids': [(4, target.id)]})
            linked.append(target_xmlid)
        result[role_xmlid] = {'linked': linked, 'skipped': skipped}
        if skipped:
            _logger.info(
                "Role %s: linked %s, skipped (module not installed) %s",
                role_xmlid, linked, skipped,
            )
    return result


def post_init_hook(env):
    _sync_role_implications(env)
    _sync_scheduler_read_access(env)
    _hold_for_provisioning(env)


def _hold_for_provisioning(env):
    """A database installed BY THE PROVISIONING ENGINE (it sets NC_RELEASE_HOLD=provisioning for its ``odoo -i``) is
    held by the release gate from this commit on, until the engine has validated it and opened it. Any other install
    (a developer database, a test fixture) is not held: it is READY as soon as its code and modules agree."""
    import os
    from . import release_gate
    if os.environ.get(release_gate.HOLD_ENV) == 'provisioning':
        release_gate.set_hold(env.cr, 'provisioning')
        _logger.info("Release gate: %s is held for provisioning until the engine validates it", env.cr.dbname)
