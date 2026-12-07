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
