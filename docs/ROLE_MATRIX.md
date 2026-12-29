# NCollection Tenant Role Matrix

Status: Authoritative (referenced by ARCHITECTURE_SECURITY.md §11 checklist)

Source of truth pairing: this document ↔ `ncollection_core/hooks.py::ROLE_IMPLICATIONS`
and `ncollection_core/security/role_groups.xml`. **They must change together**, and
that is now actually enforced (#382):

- **`scripts/ci/check_role_matrix.py`** parses **§2 of this file** and fails CI's lint
  job and pre-push if it disagrees with `hooks.py::ROLE_IMPLICATIONS` or with
  `tests/test_roles.py::MATRIX_ALLOWED_DIRECT`. It runs on the host, because the Odoo
  container mounts only `custom_addons/` and `oca/` and cannot read `docs/`.
- The transitive-closure test in `ncollection_core/tests/test_roles.py` fails CI when a
  role's implied set in a real database exceeds what the allowlist permits. **It has
  never read this file** — the banner used to imply it did, which is the overclaim
  #382 was filed about.

**Only §2 is machine-checked.** §3 (inheritance chains), §4 (decisions) and §5
(escalation checklist) are human-maintained prose and are verified by nobody — §3 in
particular restates §2 and can drift silently. Stated so a reader knows which parts of
this document are guaranteed and which are a promise.

**§2 cell format is strict**, because a half-understood cell is how a document and its
code drift apart while a checker reports clean. Columns 2 and 3 accept only
`` `module.xmlid` `` in backticks, a role name, or a role name with a `(qualifier)` —
comma-separated. Prose belongs in the Rationale column.

Task: [P1-T08]. Audited by: [P1-T21] Phase-1 security audit.

---

## 1. Design rules

1. **Ring-3 safety.** Provisioning installs only the plan's modules
   (ARCHITECTURE_SECURITY §4). Role XML therefore contains **zero** references
   to optional-module groups; those are runtime-linked by
   `_sync_role_implications()`, which skips modules that are not installed.
2. **Re-sync contract.** After any module install/upgrade on a tenant DB,
   `_sync_role_implications(env)` must be re-run (wired via provisioning
   P2-T01 and config sync P2-T03). Idempotent by design.
3. **Roles are additive.** Checkbox groups in one category ("NCollection
   Roles"); a user may combine roles (e.g. Manager + Sales). There is no
   exclusive-selection radio.
4. **Escalation audit.** Any change widening a chain must update this file in
   the same PR, or CI fails.

## 2. The matrix

| Role (xml-id) | Implies (static, base only) | Implies (runtime-linked, when module installed) | Rationale |
|---|---|---|---|
| **Employee** `group_role_employee` | `base.group_user` | — | Self-service floor: own documents only. Every other role stands on it. |
| **Sales** `group_role_sales` | Employee | `sales_team.group_sale_salesman` | Own-documents salesperson scope (leads, quotations, SOs). NOT `..._all_leads` — that is Manager territory. |
| **Warehouse** `group_role_warehouse` | Employee | `stock.group_stock_user` | Operational stock user: receipts, deliveries, transfers. Not inventory *manager* (adjustments/config stay above). |
| **HR** `group_role_hr` | Employee | `hr.group_hr_user` | HR officer: employee records administration. Not HR manager (contracts/payroll config stay above). |
| **Accountant** `group_role_accountant` | Employee | `account.group_account_user` | Full accounting features (Odoo "Show Full Accounting Features"). Financial WRITE role. |
| **Manager** `group_role_manager` | Employee | `sales_team.group_sale_salesman_all_leads`, `stock.group_stock_user`, `hr.group_hr_user` | Department-level oversight: ALL-documents sales visibility + operational access across installed op modules. Deliberately NO financial groups and NO Settings. |
| **CEO** `group_role_ceo` | Manager (chain) | `account.group_account_readonly` | Sees everything; financials strictly READ-ONLY (`group_account_readonly`, never `group_account_user`). No Settings. |
| **Owner** `group_role_owner` | CEO (chain), `ncollection_core.group_tenant_admin` | `account.group_account_user`, `purchase.group_purchase_manager`, `stock.group_stock_manager`, `ncollection_uae_einvoicing.group_einvoice_manager`, `base.group_partner_manager`, `mass_mailing.group_mass_mailing_user`, `base.group_allow_export`, `payroll.group_payroll_user`, `product.group_product_manager`, `sales_team.group_sale_manager`, `account.group_account_manager`, `account.group_validate_bank_account`, `hr.group_hr_manager`, `hr_holidays.group_hr_holidays_manager`, `hr_attendance.group_hr_attendance_manager`, `hr_expense.group_hr_expense_manager`, `hr_recruitment.group_hr_recruitment_manager`, `payroll.group_payroll_manager`, `project.group_project_manager`, `hr_timesheet.group_timesheet_manager`, `ncollection_construction.group_admin`, `ncollection_whatsapp.group_admin`, `point_of_sale.group_pos_manager`, `mrp.group_mrp_manager`, `fleet.fleet_group_manager`, `im_livechat.im_livechat_group_manager`, `helpdesk_mgmt.group_helpdesk_manager`, `spreadsheet_dashboard.group_dashboard_manager`, `mail.group_mail_canned_response_admin`, `maintenance.group_equipment_manager`, `event.group_event_manager`, `survey.group_survey_manager`, `lunch.group_lunch_manager`, `ncollection_approvals.group_approval_purchase_department`, `ncollection_approvals.group_approval_purchase_finance` | Full control of THEIR workspace incl. billing and user management, through `group_tenant_admin` (the Workspace Administration Center). NOT `base.group_system` / `base.group_erp_manager` (Option A): a tenant Owner is a business administrator, not a platform technical administrator, and cannot run server-side code, edit security or manage modules. `base.group_system` implies `group_tenant_admin`, so platform staff keep every workspace-admin right. Financial write overrides CEO's read-only. |

## 3. Inheritance chains (transitive view)

```
Employee ── base.group_user
Sales ────── Employee + [sale_salesman]
Warehouse ── Employee + [stock_user]
HR ───────── Employee + [hr_user]
Accountant ─ Employee + [account_user]
Manager ──── Employee + [salesman_all_leads, stock_user, hr_user]
CEO ──────── Manager + [account_readonly]
Owner ────── CEO + group_tenant_admin + [account_user, purchase_manager, stock_manager, partner_manager, mass_mailing_user, allow_export, payroll_officer, and since 2026-12-29 the top level of every application: §4 D11]
```

Bracketed = runtime-linked (present only when the module is installed).

## 4. Explicit decisions & their reasons

| # | Decision | Reason |
|---|---|---|
| D1 | Owner implies `base.group_system` | "Full control incl. billing" requires Settings/user management. Accepted risk pre-P1-T11; that task strips Apps/debug/technical surface. Approved 2026-07-19 (issue #9 plan gate). |
| D2 | CEO gets `account.group_account_readonly`, never `account_user` | Issue text: "read-only financials". The readonly group is the exact Odoo mechanism. |
| D3 | Owner adds `account_user` despite inheriting CEO's readonly | implied_ids are additive — readonly + user = user wins (superset). Owner must be able to act on billing. |
| D4 | Manager gets `..._all_leads`, Sales only `..._salesman` | Department-level vs own-documents is exactly the difference between these two Odoo sales groups. |
| D5 | Manager gets NO financial group | Financial visibility at management level is CEO/Accountant/Owner territory; least privilege (ARCHITECTURE_SECURITY principle 5). |
| D6 | No role implies portal/public groups | Internal-user roles only; portal access is P6-T02 scope. |
| D8 | The scheduler service account is NOT in this matrix's inheritance graph | `group_cron_service` (#347) is not a human role. It is the identity tenant crons run as, so Ring-2 licence enforcement applies to scheduled work — an `ir.cron` with no `user_id` runs as superuser, and `env.su` bypasses Odoo's access-check machinery entirely (`check_access`/`has_access`/`_filtered_access` all short-circuit before any override, and `search()` ignores ACLs). It carries NO implied groups and appears in no inheritance chain. |
| D9 | The scheduler gets per-model read-only ACLs, never app-user groups | The first attempt granted `sales_team.group_sale_salesman_all_leads`, `stock.group_stock_user` and `hr.group_hr_user` under a comment saying "read grants only". Review proved that false: those carry write/create on `sale.order`/`crm.lead` and **unlink** on stock lots, packages and `hr.employee` — the delete rights of three apps for a non-interactive account. Replaced with read-only (1,0,0,0) rows on exactly the five models the detectors read (`sale.order`, `account.move`, `hr.attendance`, `stock.quant`, `stock.warehouse.orderpoint`), created in code because a CSV row cannot be conditional on a module being installed. Write access is `ncollection.alert` only, no unlink. |
| D10 | Owner gets `purchase.group_purchase_manager` and `stock.group_stock_manager`. **No new NCollection role, and Manager/CEO get NO purchase group.** | Purchase and Inventory-administrator screens were unreachable by every role. Verified in Odoo's group and rule data: neither purchase group implies an accounting group, and `stock.group_stock_manager` implies `stock.group_stock_user`; Owner already holds `account.group_account_user` and `base.group_system`, so these add no accounting or administration right it lacks. **Why not Manager/CEO (tried and withdrawn):** `purchase.group_purchase_user` carries write/create on `account.move`, limited by the record rule "Purchase User Account Move" to vendor bills/refunds/receipts — still a financial write, which D5 denies Manager and D2 denies CEO (found by probing the live ORM rights per role, not by reading the matrix). Purchasing and Inventory-manager *personas below Owner* are plain Odoo group assignments (`purchase.group_purchase_user` / `_manager`, `stock.group_stock_manager`) made by the Owner in user management; their vendor-bill write is Odoo's own design for those groups. `purchase.group_purchase_manager` also carries write on `product.supplierinfo`, `product.pricelist.item` and `res.partner`; Owner (system administrator) loses nothing by holding it. Manager/CEO purchasing visibility stays an open decision (a read-only grant would need new ACL rows). Rollback: delete the three list entries and re-sync. |
| D11 | Every Owner gets the TOP level of every application the company has (owner decision 2026-12-29, replaces the one of 2026-12-22) | A company must be able to use all it was given without asking the platform for a right. Consequences accepted with it: every Owner sees wages (`hr.group_hr_manager`, through Payroll Manager as well) and may change accounting settings. Never a technical or platform group: `role.FORBIDDEN_GROUPS` still applies, the audit log manager and the job queue stay out. Enforced by `test_roles.py::test_the_owner_holds_the_top_level_of_every_application`. |
| D7 | Cross-module links via runtime hook, not manifest deps or bridge modules | Hard deps would force-install all ERP modules on every tenant, breaking Ring 3. Bridge modules (4 extra addons) deferred as unnecessary weight; revisit if the re-sync contract proves fragile. Approved 2026-07-19 (issue #9 plan gate, Option A). |

## 5. Escalation-audit checklist (P1-T21 input)

- [ ] Each role's transitive `implied_ids` closure matches §2 exactly (automated: `test_roles.py::test_no_unexpected_escalation`)
- [ ] No role reaches `base.group_erp_manager`/`base.group_system` except Owner
- [ ] CEO cannot post/modify journal entries on a full-accounting tenant
- [ ] Manager sees no Accounting menus
- [ ] Employee sees only self-service surface
