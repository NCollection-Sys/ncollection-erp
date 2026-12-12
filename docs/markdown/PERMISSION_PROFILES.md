# Permission profiles, roles and users (R14)

Three layers, all of them Odoo's real security objects:

| Layer | Model | Made of | Enforced by |
|---|---|---|---|
| 1. Module Permission Profile | `ncollection.permission.profile` | real `res.groups` of ONE application | the ACL rows and record rules of those groups |
| 2. Role | `ncollection.role` | profiles (+ loose groups, kept for existing custom roles) | same |
| 3. User | `res.users` | roles, DERIVED from the groups the user holds (`nc_role_ids`) | same |

There is no permission engine of our own. Hiding a button is never the control: every rule below is checked in
the ORM, so a crafted JSON-RPC call meets it too.

## Rules (code: `models/permission_profile.py`, `models/role.py`)
- A profile carries only groups of its application (`group.privilege_id.category_id` child of the profile's
  application). Groups with no application (settings groups, multi-company...) cannot be in a profile.
- Never a group that reaches administration, on the transitive closure: `base.group_system`,
  `base.group_erp_manager`, `group_tenant_admin`, the Owner role group, service accounts, portal/public,
  System Branding Manager (`role.FORBIDDEN_GROUPS`). A role made of profiles therefore cannot either.
- Only a workspace administrator (`group_tenant_admin` + Settings policy section `roles` at `edit`) defines
  profiles and roles. The Owner is such an administrator and is never `base.group_system` (Option A).
- Fail closed: changing a profile or a role re-applies it to every holder at once. New groups are added; dropped
  groups are removed unless another role the user still holds justifies them. Archiving a profile removes its
  groups from the roles (and so from the users). A profile still used by a role cannot be deleted.
- Sessions: Odoo checks groups on every request and clears its group caches when `group_ids` change, so a
  removed right is gone on the user's next request. No re-login is needed and none is relied on.
- Audit: every profile create / change / delete and every re-application to holders is an administrative audit
  row (`ncollection.auth.log`, event `role_define` / `admin_roles_change`), with actor and the groups, no secret.

## Security test matrix (`tests/test_permission_profiles.py`, tag `nc_permission_profiles`)
| # | Step | Expected | Test |
|---|---|---|---|
| 1 | Owner creates a profile | created, real group | test_01 |
| 2 | Non-administrator creates a profile (RPC) | AccessError | test_02 |
| 3 | Non-administrator edits / deletes a profile or role | AccessError | test_02 |
| 4 | Profile with the Owner role group | refused | test_04 |
| 5 | Profile with `base.group_system` / `base.group_erp_manager` | refused | test_04 |
| 6 | Profile with `group_tenant_admin` | refused | test_04 |
| 7 | Profile with another application's group | refused | test_07 |
| 8 | Profile with no group | refused | test_07 |
| 9 | Role composed of a profile | role has the profile's groups; matrix from ACL rows | test_09 |
| 10 | Role given to a user | user holds the real group | test_09 |
| 11 | ACL enforced | write on `res.partner` denied before, allowed after | test_09 |
| 12 | Group added to a profile | holders gain it | test_12 |
| 13 | Group removed from a profile | holders lose it, next check denied | test_12 |
| 14 | Removed group justified by another role | kept | test_14 |
| 15 | Profile archived | holders lose its rights; restored on unarchive | test_15 |
| 16 | Delete a profile used by a role | refused | test_15 |
| 17 | Profile taken out of a role | holders lose its rights; then deletable | test_15 |
| 18 | Owner manages profiles | allowed (not arbitrarily blocked) | test_01 |
| 19 | Owner is never system administrator | no `group_system`, no `group_erp_manager` | test_01 |
| 20 | Role from profiles grants administration | never (`grants_administration` False) | test_09 |
| 21 | Audit rows | profile created, role re-applied | test_21 |
| 22 | Role on a portal user | refused, no group given | test_22 |

## Migration inventory
- Upgrade adds two tables (`ncollection_permission_profile`, its two relation tables) and one column-free
  Many2many on roles. **No user's groups change on upgrade**; no role is rewritten.
- Standard roles: unchanged (still data, still by external id).
- Existing custom roles: keep their `custom_group_ids`; profiles are optional and can be added later.
- No profile is seeded: a workspace starts with none and its access is exactly what it was.
- Rollback: uninstalling is not needed; a database without profiles behaves as before.

## Role assignments and provenance (`ncollection.role.assignment`, 19.0.1.50.0)

Each time a custom role is given to a user, one assignment row records the groups the role ADDED (the groups the
user did not already hold). Taking the role away, or narrowing a profile, removes only those groups, and only
when no other held role or standard role still implies them. A group the user held before (a direct, hand-given or
legacy assignment) is never removed by a role change. Users who held a custom role's groups before this version
are imported by the migration with `provenance_known = False`: for them nothing is ever removed automatically.

A custom role that still has assignments cannot be archived (remove it from its users first). A profile that is
the only source of groups for a role in use cannot be archived. Profiles and assignments are readable only by
Workspace Administrators.

## How effective permissions are calculated

Odoo enforces access from the user's groups only (`res.users.group_ids`). This layer decides what is in that set:

1. Groups held directly (including legacy assignments made before roles existed).
2. Standard roles: their real `res.groups` (and implications).
3. Custom roles: their loose groups + the groups of their ACTIVE profiles.
4. Implied groups: the closure of all the above (`all_implied_ids`). A profile or role whose closure reaches a
   forbidden administration group (`base.group_system`, `base.group_erp_manager`, the Tenant Administrator, the
   Owner) is refused at write time, including an implication added to a group later.
5. Odoo then applies ACL rows (`ir.model.access`) and record rules (`ir.rule`) of that set, and company rules of
   the user's allowed companies.

`res.users.nc_effective_access()` (Workspace Administrators only) returns, for one user: assignments with their
provenance, standard roles, direct groups no role explains, the effective closure, whether the user is a system
administrator, ACL model count, record rule count, and companies.

## Server-side checks added where groups alone were not enough

- Export: Odoo's `/web/export/csv` and `/web/export/xlsx` did not check `base.group_allow_export` (only the button
  did). `controllers/export_guard.py` now refuses the request without it.

## Operation-level matrix on Accounting (`ncollection_account_core/tests/test_r14_operation_matrix.py`, tag `nc_r14_ops`)

Profiles created by the Owner (not a system administrator): Accounting read-only, Billing, Export. Asserted:
no role = no read; read-only = read only (create / write / delete / post / reverse refused); Billing = create,
post, reverse; two roles compose and revoking one keeps what the other gives; profile narrowing reaches holders at
once; CSV / XLSX export refused without the Export profile and allowed with it (real HTTP); JSON-RPC post / create
refused for read-only; report PDF URL refused without access; another company's invoice invisible and unreadable;
a user cannot give itself roles, edit a profile or write its own groups; the effective-access report is correct
and refused to non-administrators. Odoo Community has no "approve" step on invoices: approval workflows are
`ncollection_approvals`, out of this matrix. Cross-tenant isolation is database-per-tenant (`db_filter`), covered
by the routing and e2e suites, not by an in-database test.

## Unified permission management (owner directive four, requirement 1 — `ncollection_core` 19.0.1.53.0)

One engine, one screen. There is no second permission engine: everything below is the R14 chain
(access level → role → user → real `res.groups` → Odoo's ACL rows and record rules).

| Need | How |
|---|---|
| One screen | **Settings › Users & Access › Roles & Permissions**. The separate "Module Permission Profiles" menu is gone; a custom role's form lists its **Application access** (one line per application level), and a level can be opened or created from there. |
| Every installed module discovered | `ncollection.permission.profile._nc_discover()` registers each permission group (with a privilege) of every installed business application as a read-only **discovered** level (`discovered=True`, `source_group_id`). Technical categories, user types, the product's standard-role groups and anything whose closure reaches administration (`FORBIDDEN_GROUPS`) are never offered. Names are written in every installed language from Odoo's own translations. |
| New module registers itself | `res.groups._register_hook` runs discovery on every registry load (savepoint, no-op unless the set of installed modules changed — md5 in `ncollection_core.permission_discovery`), so a module installed by the platform's loader is registered with no click. "Find new applications" on the Roles list forces it. A module that goes away: its unused level is archived. |
| Default deny | A discovered level is held by nobody until an administrator puts it in a role. Discovery never writes a user's groups (test `test_02`, `test_08`). |
| Multi-application profiles | A custom role = a multi-application permission profile: any number of levels of any applications (`test_04`). |
| Several per user | **Change roles** on the user form (dialog over the guarded `res.users.nc_set_roles`) — needed because the least-privileged Owner (Option A) cannot write `res.users` and the form is read-only for them. |
| Effective permissions / revocation | Union of every role's groups; removing a role removes only what its assignment added and no other role still gives (`test_04`, `test_10`). |
| No escalation | Unchanged R14 guards + a discovered level's groups can never be changed (`test_03`, `test_05`). |
| Server-side | ORM / RPC / import (`load`) / company record rules are Odoo's, on the same groups (`test_06`, `test_07`); Playwright checks the restricted user's RPC before / after grant and after revoke. |

Defects found and fixed while unifying (both pre-existing in R14):

1. **A custom role could disappear from a user and become irrevocable.** `nc_role_ids` was derived from the groups and
   two custom roles with the same groups each "covered" the other, so the user showed no role and removing it removed
   nothing. Custom roles now come from the stored assignments (`_nc_current_roles`); standard roles stay derived; equal
   roles are tie-broken by id. Regression test `test_10`.
2. **Deleting an assigned custom role left orphan rights.** The assignments cascaded away and the groups stayed on the
   users with no record of why. Delete is now refused while assigned (same rule as archive). Test `test_11`.

Migration (19.0.1.53.0 `post-migrate`): adds discovered levels only; proof in
`owner_directive_four/evidence/permission_migration_and_baseline.txt` (every user↔group link and every assignment
byte-identical before / after; the previous code still starts on the upgraded database). Rollback: restore the
pre-upgrade backup, or keep the database and run the previous code (the two new columns are ignored).

Odoo 20: only public ORM APIs are used (`res.groups.privilege_id`, `ir.module.category`, `_register_hook`); the
privilege model is the Odoo 19+ structure the Odoo 20 security migration keeps.

Browser evidence: `owner_directive_four/evidence/screenshots/perm_*` (English and Arabic RTL; Owner builds a
two-application role, gives it, the restricted user's server calls are refused → allowed → refused again).
