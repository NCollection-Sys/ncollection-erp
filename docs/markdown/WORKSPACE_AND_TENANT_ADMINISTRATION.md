# Workspace Administration and Tenant Administration

Two screens, one rule set. **Workspace Administration** is what a company's own administrator uses inside their workspace.
**Tenant Administration** is what a Platform Administrator uses, from the platform, on one company's workspace. Both end in the
same methods on `res.users` inside the tenant database, so a rule exists once.

```
Platform (ncollection_saas)                       Tenant database (ncollection_core)
 Tenants > <company> > Users & Access
   ncollection.tenant._nc_admin_call  ──JSON-2──▶  ncollection.admin.service  (config-sync service account only)
   (authorise: group + allow-list + ready)           │  fixed keys, managed accounts only, superuser for ONE operation
                                                      ▼
 Workspace Administration (owner) ───────────────▶  res.users.nc_set_roles / nc_reset_password / nc_set_active
                                                    ncollection.role (a VIEW of real res.groups)
                                                    ncollection.auth.log (audit, no secrets)
```

## Roles and permissions: no engine of our own

`ncollection.role` is a translated name for a set of **real `res.groups`**. What a person may do is decided by those groups,
their `ir.model.access` rows and record rules, exactly as before.

| | Standard role | Custom role |
|---|---|---|
| Defined by | the product (`data/role_templates.xml`) | the workspace administrator |
| Groups | external ids, resolved at use (`group_xmlids`) | `custom_group_ids` |
| Application missing in this workspace | `available = False`, `missing_apps` says which | n/a |
| May grant administration | only `administrator` | never (`FORBIDDEN_GROUPS` + the whole implied closure) |

* Holding a role = holding **all** of its groups (`all_group_ids`). `res.users.nc_role_ids` is *computed* from the groups; its inverse
  adds / removes real groups. There is no stored assignment that could drift from what Odoo enforces.
* The role shown for a person is the most specific one (Sales Manager covers Sales User).
* Removing a role removes the groups only that role justified; groups another held role needs stay.
* Guards (in `res.users._nc_apply_roles`): only an administrator gives or takes administration; nobody hands out a group they do not
  hold; the last Administrator can never be removed or deactivated; roles apply to the workspace's own users only (not portal,
  not the platform proxy).
* The **access matrix** ("What this role allows") is read from `ir.model.access` when opened and never stored, so it is what Odoo enforces.
  There are no checkboxes that "change" a permission: rights come from groups.
* Standard roles shipped: Administrator, Finance Manager, Accountant, Sales Manager / User, Purchase Manager / User,
  Inventory Manager / User, HR Manager / User, CRM Manager / User, Reports Viewer. The eight legacy roles (`group_role_*`,
  `docs/ROLE_MATRIX.md`) are unchanged; the standard roles are built on them.

## Passwords

* The platform stores none. A **temporary** password is generated inside the tenant (`secrets`, 16 characters, no look-alikes)
  and returned once to the administrator who asked; a **typed** password travels in the request body to the tenant and is cleared
  from the dialog row before the call (like Odoo's own Change Password dialog).
* The tenant stores Odoo's hash. Neither password is written to a log, an audit row, the chatter or any record of ours
  (asserted by tests and by the live check, which searches the databases for the value).
* A reset sets `nc_must_change_password`. `ir.http._authenticate` then sends every web page to `/ncollection/password/change`
  and refuses every RPC route until the person has chosen their own password (they must give the one they were handed). The session is
  ended afterwards. Bearer-token API clients (`ncollection_api`) are not session users and are unaffected.
* A platform administrator's *entry* session (the passwordless proxy) cannot set passwords inside the workspace
  (`res.users.write` guard): the platform's Tenant Administration is the way.

## Tenant Administration (platform)

`ncollection.tenant` form pages: Overview, Subscription, **Users & Access**, Platform Access, System, Modules, Configuration Sync.

* **Authorisation, on every call, server-side:** platform administrator group **and** on this tenant's `platform_admin_ids` allow-list
  (the list that already governs Enter Company) **and** the tenant database is `ready`. The database name is the registry's, never the caller's.
* **Transport:** the existing per-tenant derived bearer over JSON-2 (`derive_tenant_key`), `Host: <db>.<base domain>`. The service
  account stays least-privilege (config only): it may call the methods of `ncollection.admin.service` and nothing else; those methods
  accept a fixed set of keys, refuse service / cron / proxy / portal accounts and run as the superuser for that one operation
  (the documented platform -> tenant elevation). The seat limit, last-Administrator rule and forbidden groups still apply because they live
  in `res.users` / `ncollection.role`, not in the caller.
* **Identification of the Tenant Administrator:** the login recorded at provisioning (`admin_login`) is flagged in the user list, with
  *Reset password* and *Roles* on its row, and a *Reset administrator password* button on the page.
* **Audit:** the platform writes a chatter note (who, what, never a secret); the tenant writes `ncollection.auth.log` rows with
  `actor_ref = platform:u<id> (<name>)`, the target user and a short detail. `actor_ref` is honoured only when the environment was
  elevated by code, so a client-sent context cannot forge it.

## Delete Tenant (platform)

Tenants list or form > **Actions > Delete Tenant** (`ncollection_saas/models/tenant_deletion.py`). For disposable and
test tenants: it removes the tenant permanently.

- **Who.** A Platform Administrator on the tenant's `platform_admin_ids` allow-list, checked server side on every call
  (opening the dialog, deleting, retrying). Tenant Owners and tenant users never see the platform at all.
- **What the browser sends.** The tenant id and the identifier typed in the dialog. The database name, the filestore
  path and the routing come from the trusted tenant record; the typed identifier must equal its database name exactly.
- **Refused before anything is touched.** The platform's own database, `ncollection` and every reserved / fixture name;
  a name that is not a strict tenant identifier; a database not owned by exactly one tenant record; a tenant that is
  provisioning, has a queued or running provisioning job, is held `upgrading`, or is a target of an in-flight Fleet
  Migration; a tenant named in the system parameter `ncollection_saas.tenant_delete_protected` (comma separated).
- **The run.** Database (`DROP DATABASE ... WITH (FORCE)`: every session ends, so an entry token or session can never be
  used again), filestore (resolved under the server's `data_dir/filestore` and asserted to be inside it), then the
  platform records: subscriptions, then the tenant row, with its domains, backups (rows and files), provisioning jobs,
  fleet lines, module overrides and allow-list by cascade. Invoices keep their rows, with the tenant link cleared.
  Routing needs no cleanup: a host routes to the database of the same name, which no longer exists.
- **Audit.** `ncollection.tenant.deletion` (Business Management > Tenant Deletions) outlives the tenant: who, which tenant
  and database, when, the state (Delete requested / Deleting / Deleted / Delete failed), which steps completed and the
  failure reason. Never a password or token.
- **Failure.** Any step that raises is recorded as **Delete failed** with the step it stopped at; nothing after it ran.
  **Retry** re-checks the authority and the refusals and resumes; every step is idempotent.

## Workspace Administration (tenant)

Menu root `Workspace Administration` (administrators only): Overview, Users (with **Add User**), Roles & Permissions, Teams & Departments,
Security, Company, Appearance, Document Stamps, Print Settings, System. Every screen reads real records.

* Users: list/form with role, last sign-in, "must change password"; reset password, activate / deactivate (existing guards), roles.
* Security: the audit log (`ncollection.auth.log`): sign-ins, password events, role and user changes, platform entry / exit / refusal.
* System: the plan and licence, **read only** (the licence is the platform's decision; see `ncollection.workspace.config.write`).
* Teams & Departments: opens HR's departments when HR is part of the workspace; says so when it is not (a foundation, not a second
  organisation model).
* A company administrator cannot manage other tenants, cannot widen the licence, and cannot create platform roles.

## Settings: one app, governed by the platform (final review, 2026-11)

The tenant's **Settings** app is the former Workspace Administration (same menu record, renamed). Odoo's own Settings
(`base.menu_administration`, `base.group_system` only) is renamed **Technical Settings**, so platform staff never see two
apps called Settings. Every page keeps the data where it always lived (`res.company`, `res.users`, `ncollection.role`,
`ncollection.business.settings`, `ncollection.document.stamp`, ...): **no setting is stored twice**, and existing values
are untouched by the upgrade.

**Sections and levels** (`ncollection_core/models/settings_policy.py`). Each page is a section with a level:
`hidden` < `view` < `edit` < `administer` (= edit + may delegate). Sections: Overview, Users, Roles & Permissions, Teams &
Departments, Security, Company, Business Settings, Accounting Defaults, Document Layout, Appearance, Document Stamps,
Print Settings, Interface Text, **Sales Settings, Purchase Settings, Inventory Settings**, Audit Log, AI Assistant,
System.

**Sales / Purchase / Inventory Settings** (acceptance review of `7a3c297`). The same Business Settings page
(`ncollection.business.settings`, the existing safe engine: an explicit allow-list per module, each value validated
against Odoo's own field and applied where Odoo stores it, `res.config.settings.execute()` never called, so nothing is
ever installed), split into one section per application. Each setting belongs to ONE section
(`_nc_setting_sections`); the page opened from a section's menu shows that section only, at the user's level
(hidden = not read, view = read-only, edit = saved), and the server checks the level again for every changed value.

| Section | Settings (Odoo's own field names) | Module |
|---|---|---|
| Sales | quotation validity, online signature / payment, prepayment %, lock confirmed sales, sale warnings, invoicing policy (`ir.default`; automatic invoicing reset off as Odoo does), discounts, pro-forma, automatic invoice, variants, units of measure | `ncollection_sale_documents` |
| Purchase | lock confirmed orders, order approval + amount, purchase warnings, receipt reminder | `ncollection_purchase_documents` |
| Inventory | lots & serial numbers (Odoo's own refusal while tracked products exist is kept), lots on delivery slips, packages, consignment, stock warnings, signature, reception report, annual inventory day / month | `ncollection_stock_barcode` (the NCollection module every Inventory tenant gets) |

Deliberately NOT offered: anything `module_*` (it installs code), Storage Locations and Multi-Step Routes (Odoo's
settings page also (de)activates warehouse operation types and views; doing half of that would leave warehouses
inconsistent), and many2one settings across companies. Entitlement: Sales needs `sale`, Purchase `purchase`,
Inventory `stock`. These three menus are exempt from the "native front door follows Accounting" rule
(`SETTINGS_SECTION_MENUS`): a Settings page follows its own application. Tests:
`ncollection_sale_documents/tests/test_settings_sections.py` (admin save + reload, unchanged values left alone, plain
user refused, Sales delegate limited to Sales, platform stops delegation, view-only refused on save, hidden neither
read nor written, menu hidden), plus one test file each in the Purchase and Inventory modules.

**Platform-granted capability: Receipts & accounting (read only).** A Workspace Administrator holds no accounting role
by default, so they cannot read payments and the receipt route answers 403. That default is deliberate, not a missing
group: a receipt shows the payment, its partner and the reconciled documents, which is accounting data. Balance Cloud
Management can now GRANT it per plan or per tenant (policy line "Receipts & accounting (read only)"):

* OFF unless a line grants it (the opposite of a section's default); a tenant override can only restrict it; without an
  accounting application nothing is granted. Pushed as `receipts: granted / denied` in the same `settings_policy` JSON.
* Applied in the tenant by making `group_tenant_admin` imply `ncollection_account_core.group_platform_receipt_access`,
  which implies Odoo's own `account.group_account_readonly`: Odoo's ACLs and record rules decide every read; no
  posting, no payment, no `base.group_system`, no route bypassed. Odoo 19 computes implied membership, so revoking
  removes it at once. A tenant cannot grant it to itself (the field is platform-only).
* Tests (`ncollection_account_core/tests/test_receipt_access.py::TestPlatformReceiptCapability`, real report route):
  granted administrator 200, restricted administrator 403 on `account.payment`, revoking gives 403 at once, an ordinary
  user 403 even when granted, a tenant write of the grant refused.

**Effective level, most restrictive wins:**

| # | Layer | Where | Can it widen? |
|---|---|---|---|
| 1 | Platform restriction: plan default, lowered by a per-tenant override | platform (`ncollection_saas`, plan / tenant forms > Settings Policy) | the override can only LOWER the plan (constraint) |
| 2 | Entitlement: a section whose application is not licensed is hidden (Accounting Defaults, Audit Log, AI) | platform, from `_nc_effective_module_list` | no |
| 3 | Tenant delegation: only where (1) says administer AND the section is delegable | tenant (Settings > Delegated Settings) | no: a delegate gets `edit` on that section only |
| 4 | User role: Odoo groups, ACLs, record rules | tenant | no |
| 5 | Company: records stay company-scoped; company fields only for the user's companies | tenant | no |

Delivery: config-sync pushes the computed levels as JSON into `ncollection.workspace.config.settings_policy` (a synced,
platform-only field: a tenant Owner cannot write it). The key is sent only once a plan or tenant line exists, so a tenant
not yet upgraded keeps syncing. With nothing pushed, every section is `administer`: the upgrade changes nothing until the
platform decides. Every policy change is noted on each affected tenant's chatter (who, section, old -> new).

**Enforcement is server-side**, on the real write paths: the company delegation guard (each company field belongs to ONE
section), user administration (`nc_*` methods), roles, interface texts, document stamps, print settings, the AI free-text
switch. Hidden sections lose their menus (`ir.ui.menu._visible_menu_ids`); a view-only section refuses writes with an
AccessError. The platform's own service channel (superuser) passes, as before.

**Delegation is group membership** (Odoo's own store: ACLs and the menu cache key on groups). Delegable sections: Company,
Business Settings, Accounting Defaults, Document Layout, Appearance, Document Stamps, Print Settings, Interface Text,
Sales / Purchase / Inventory Settings. Never delegable: Users, Roles, Teams, Security, Audit Log, AI, System, Overview. Delegation changes are recorded in the
interface-text history.

**Permission matrix** (`ncollection_account_core/tests/test_tenant_admin_matrix.py`, 6 roles x 21 checks, plus the receipt
route per role): Owner and Tenant Administrator reach and save every page; Accounting Manager sees only Document Stamps
(the role already implies Document Stamp Manager) and cannot change company defaults; Accountant, read-only and plain
users see no Settings app and every save is refused; nobody but platform staff holds `base.group_system`.

## Apps, Developer Mode and "Become Superuser" (platform only)

* **Apps** (`base.menu_management`) is hidden in a tenant for everyone but the real superuser and the platform administrator
  (`ir.ui.menu._ncollection_platform_only_menu_ids`); the menu is only the UI half. `ir.module.module` refuses `web_search_read` /
  `web_read` too (`_nc_assert_module_management_allowed`), so the direct URL to the Apps action shows nothing.
* **Developer Mode** is Odoo's native one (Settings > Activate the developer mode, or `?debug=1`). It sticks for the tenant **Owner**, the
  platform administrator and the superuser, and is stripped for every other user (`ir.http._handle_debug`). The web client is an
  `auth='none'` route, so the gate reads the session's user after Odoo's own session-token check (`_nc_debug_user`); a stale or forged
  session fails closed. Developer Mode grants no right: Apps and module management stay refused as above.
* **`/web/become`** (the developer menu's *Become Superuser*) is refused for anyone but the platform administrator and the superuser
  (`ncollection_core/controllers/app_routes.py`). Odoo grants it to every system user, and a tenant Owner is one; as the superuser an
  Owner passed every `env.su` escape, module installation included. Fixed in the Platform UX sprint (2026-11); a runtime that has not
  been restarted on this code still has the hole.
* Contact **Website** placeholder: `e.g. https://www.<platform domain>` from `ncollection_saas.base_domain` (else `NC_BASE_DOMAIN`);
  the field itself stays empty (`ncollection_core/models/res_partner_website.py`).

## The tenant Owner is a business administrator, not a platform technical administrator (Option A)

**Decision (approved, final):** the Owner role no longer implies `base.group_system` or `base.group_erp_manager`. Those two
groups are what let a tenant Owner write server-action Python, QWeb, record rules, `res.groups` and `ir.model.access`, install
modules and become the superuser; blocking each of those one method at a time does not end.

* **`ncollection_core.group_tenant_admin`** (Workspace Administrator) is the tenant-scoped administration right. The Owner role
  implies it; `base.group_system` implies it too, so the platform administrator, the `admin` account and the superuser keep every
  workspace-admin right they had. It implies `ncollection_branding.group_stamp_manager`.
* NCollection's own admin models (the Workspace Administration Center, alerts, roles, ...) are granted to `group_tenant_admin`.
  Branding's "who administers this workspace's documents" check (every stamp kind, Print Settings, a document's own stamp switch)
  is `res.users._nc_is_workspace_administrator()`: Odoo's Settings administrator in branding, `group_tenant_admin` once core is
  installed.
* **Enforced on existing databases, not only by the role definition.** A database created before Option A stores
  Owner -> `base.group_system`, and a link-only data eval never removes it (measured: a rehearsed upgrade of a real tenant left
  the Owners with `base.group_system`). `role_groups.xml` unlinks it on every upgrade of core, and
  `res.groups._nc_enforce_owner_least_privilege()` - called by the 19.0.1.27.0 migration and by provisioning (`seed_tenant.py`) -
  removes it from the role and strips direct memberships from every Owner, archived ones included. The platform entry proxy keeps
  its rights (platform staff); the platform database is never touched (it has the platform administrator group, a tenant never
  does). Idempotent.

### What the Owner administers, and where

| Capability | Where | How it is authorised |
|---|---|---|
| Users: create, roles, activate / deactivate, reset password | Workspace Administration > Users / Roles & Permissions | delegated methods (`_nc_create_workspace_user`, `nc_set_roles`, `nc_set_active`, ...): `sudo` only after the Admin Center's own check; a custom role can never carry `base.group_system`, `base.group_erp_manager` or `group_tenant_admin`; the platform entry proxy is not the Owner's to manage |
| Company identity, address, VAT, logo | Workspace Administration > Company | `res.company` delegation (below) |
| Tenant appearance (colours, login background, company stamp image) | Workspace Administration > Appearance | `res.company` delegation |
| Accounting Defaults (default accounts, journals, taxes) | Workspace Administration > Accounting Defaults | `res.company` delegation; many2one values must belong to the company |
| Business Settings: Sales, Purchase, Accounting | Workspace Administration > Business Settings | explicit per-module list (below) |
| Document Stamps, Print Settings, each document's stamp switch | Workspace Administration > Document Stamps / Print Settings; the document form | `_nc_is_workspace_administrator()` |
| Security audit log (sign-ins, administrative actions) | Workspace Administration > Security | READ on `ncollection.auth.log` (tenant rows only exist in a tenant database); no write or delete |
| Native Developer Mode | Workspace Administration > Activate Developer Mode (Odoo's own `?debug=1`) | kept by `ir.http._handle_debug` for the Owner role |

**`res.company` delegation** (`ncollection_core/models/res_company_delegation.py`): a Workspace Administrator without
`base.group_erp_manager` may write ONLY fields in `_nc_tenant_admin_company_fields()` (identity, appearance, and what Accounting,
Sales and Purchase add), ONLY on companies they belong to, and every many2one value must belong to that company (taxes and journals
through `company_id`, accounts through `company_ids`); a default sales tax must be a sales tax. Anything else is not delegated and
Odoo's own access check refuses it. Every delegated write is audited (`admin_settings_change`).

**The delegated forms in the browser (2026-11-22).** Odoo 19's `ir.ui.view._postprocess_access_rights` runs per user in
`get_view`, after the shared view cache, and sets `edit="False"` on any `res.company` form for a user without the ACL's write
right (only `base.group_erp_manager` has it). So from Option A on, the Company, Appearance and Accounting Defaults forms opened
**read-only** for the Owner although the delegation accepted the same save over RPC. `res.company.get_view` now re-enables
editing for the forms listed in `_nc_delegated_form_views()` (Company, Appearance; Accounting Defaults from
`ncollection_account_core`), and only when the form holds at least one field the user may write
(`_nc_delegated_writable_fields()`: the same allowlist, section groups, platform level and, for accounting, the tenant-administrator-only
fields). Every other field of the form is forced read-only. No ACL, group or record rule changed. Any other `res.company` view and
every server check are untouched, so a crafted save is refused exactly as before.

**Business Settings** (`ncollection.business.settings`, a wizard): an explicit, code-defined list per module - Sales: quotation
validity, online signature / payment, prepayment, discounts, pro-forma, automatic invoice; Purchase: lock confirmed orders, order
approval and its amount, purchase warnings, receipt reminder; Accounting: default sales / purchase tax, tax rounding, price
include, QR codes, amount in words, terms, incoterm, cash rounding, delivery addresses. Each value is validated against the native
field and applied where Odoo stores it (company field through the delegation, configuration parameter, or `res.groups`
`_apply_group` / `_remove_group`). `res.config.settings.execute()` is never called, so no module can be installed from here; the
company is always `env.company`, never one sent by the client.

### Intentionally platform-only (documented, not an oversight)

* Odoo's **General Settings** (`res.config.settings`) and the native **Settings** app: it also installs modules (`module_*`) and
  edits technical configuration. Settings a business owner needs are in Business Settings; the rest stays with the platform.
* **Apps** / module management, **`/web/become`**, server actions, automated actions, QWeb / view editing, record rules,
  security groups, ACLs, model and field metadata.
* **Public API clients** (`ncollection_api`): a client "acts as" a chosen user and its secret is issued only by server code; a
  tenant-safe issuance flow does not exist yet, so administration stays with the platform.
* **System Branding** (the product's own identity) - see SYSTEM_BRANDING.md.
* In native Developer Mode the Owner has Odoo's inspection tools (metadata, data, fields, computed arch, filters, "Leave Debug
  Mode"); *Edit View*, *Become Superuser* and every technical write are refused by the server, not only hidden.

### Known: non-Owner technical accounts in tenant databases

Option A governs the **Owner**. A tenant database that was not created through `seed_tenant.py` can still contain Odoo's stock
`admin`-style account holding `base.group_system` without the Owner role (measured on the dev/e2e fixtures `atlas`, `devpath`,
`e2eclienta`, `e2eclientb`, `einvdev`, `einvfull`, `uaetest`). Such an account remains a full technical administrator inside that
tenant. Provisioned tenants do not have it (the registrant becomes the Owner and is stripped). Deciding what to do with those
accounts (convert to Owner, or retire) is an operator decision, not done automatically: removing the wrong account can lock a
tenant out of its own administration.

## Verified how

`ncollection_core/tests/test_workspace_admin.py`, `test_admin_service.py`, `test_forced_password_change.py`;
`ncollection_saas/tests/test_tenant_admin.py`; `ncollection_core/tests/test_platform_ux_sprint.py` (Apps, Developer Mode, Become
Superuser, Website placeholder); `ncollection_saas/scripts/provisioning/verify_tenant_admin.sh` (a really provisioned
tenant, real HTTP, 30 checks including "the temporary password signs in, is then forced to change, and no table of either database holds it");
Playwright specs under `e2e/tests/`.

## Platform accounts are out of the workspace's reach

The accounts under `@ncollection.internal` (licence sync, scheduler, e-invoicing service) and the platform administrators'
entry proxies belong to the platform. `res.users.write` / `unlink` refuse to deactivate, reactivate, rename or delete one for
everybody but the real superuser, `sudo()` included, whichever screen the call comes from (REGRESSIONS.md R-046).

## Known limits

* A typed password is held in a transient row between the form save and the button; it is cleared first thing in the action.
* The temporary password is shown in a sticky notification: it can be read once, then it is gone (there is no "copy" of it anywhere).
* Departments / teams are HR's; there is no organisation tree of our own.

## Settings interface (owner review 2026-11)

The tenant Settings app IS Odoo's own settings view (`js_class="base_settings"`): left sidebar of apps with their icons,
search, Save / Discard, the unsaved-changes guard. Apps: General Settings (Users & Access, Company, Workspace blocks of
"Manage ..." links, each shown only at the user's level), Accounting, Sales, Purchase, Inventory (key/value settings,
hidden / read-only by level, checked again server-side on Save, which calls `execute` = the guarded save). Top menu,
like Odoo's Settings: General Settings | Users & Access | Company | Workspace.

ONE Home tile named "Settings" with Odoo's settings icon per user: a technical administrator (base.group_system,
platform staff) sees Odoo's Settings (renamed back from "Technical Settings"), which carries "Workspace Settings"; every
other user sees the workspace Settings app. Audit Log is its own Home app (companion of OCA `auditlog`).

## Owner directive five (2026-12-13): application templates, profiles on users, Edit user

### R01 One editable template per application (`ncollection_core` 19.0.1.55.0)
* Discovery (`ncollection.permission.profile._nc_discover`, run on every change of the installed module set, and by
  migration 19.0.1.55.0) creates, per installed application, **"<App> - complete"** (`nc_template = True`): the
  application's TOP offered groups (those no other offered group of the app implies) = its complete level short of
  administration. An app whose top level would reach administration gets no template (default deny). New modules get
  theirs automatically; uninstalled ones are archived by the existing discovery.
* Templates are ordinary profiles: edit, duplicate (" (copy)"), and **Restore template** puts back the generated
  groups (`nc_template_group_ids`); **Customised** shows a template that differs from them. Arabic names come from the
  same name refresh as the discovered levels, and a rename is never undone.
* **Profiles straight to users**: `res.users.nc_profile_ids` (Users form, Change roles, Invite, Edit user). A profile
  is given through a hidden one-profile carrier role (`ncollection.role.nc_single_profile_id`, unique; its groups can
  not be re-pointed), so the ONE engine (roles -> real `res.groups`, `ncollection.role.assignment` provenance) applies
  unchanged. Carrier roles are hidden from role lists.
* Combination rule (deterministic): a user's groups = the union of every role's and profile's groups (plus implied
  groups); nothing subtracts. **Effective access** lists every assignment with its source (`role` / `profile`).
* Security: giving profiles needs the Settings policy users/edit; the administration groups can never be inside a
  custom profile (existing constraint); existing permissions are unchanged by the migration (templates are new
  records, assigned to nobody).

### R03 Edit user (`ncollection.user.edit`)
One dialog: name, username, e-mail, phone, language, roles and profiles, one save. `res.users.nc_update_profile`
validates the username (format, unique among active AND archived users), refuses `__system__`, internal platform
accounts (`@ncollection.internal`) and the superuser, requires an installed language, and audits
`admin_user_update`. Roles / profiles go through `nc_set_roles` / `nc_set_profiles` (no self-elevation: the existing
`_nc_check_password_target` / administrator rules). Activate / deactivate and password reset are the existing
actions. Cross-tenant editing is impossible by construction (one database per tenant).
