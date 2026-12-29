# Application permissions: who may do what in each application, and who decides

Owner decision of 2026-12-22 (REQ-001 follow-up): **an additional Owner does not receive Sales, Accounting, HR, Point of
Sale or Helpdesk administration automatically.** Those levels are given explicitly, per person and per application, on
one screen. The rights the Owner role already had are unchanged. This page was written before the screen was built.

## 1. The rule

1. A right is always a REAL Odoo access group. Its access rows (`ir.model.access`) and record rules decide; the screen
   only shows and changes which groups a person holds. There is no second permission engine and no stored copy.
2. Nothing is given automatically beyond section 3. Installing an application gives nobody a new level.
3. Only a workspace administrator (Owner) may give or take a level, inside their own workspace database. Every change is
   checked on the server and written to the administrative audit (who, whom, which application, old and new level).
4. No level can ever carry workspace or platform administration (`role.FORBIDDEN_GROUPS`, checked on everything a group
   implies): never `base.group_system`, `base.group_erp_manager`, the Owner role or a service account.
5. Database-per-tenant is untouched: the screen reads and writes the current database only.

## 2. Available levels

Levels are the application's own groups, lowest first. One row = one application (Odoo's own division: Sales and Point of
Sale are separate rows even though Odoo files them under one heading). An application that is not installed is not listed.

| Application | Levels (Odoo group) |
|---|---|
| Sales (and CRM) | Own documents (`sales_team.group_sale_salesman`) < All documents (`..._all_leads`) < Administrator (`sales_team.group_sale_manager`) |
| Accounting | Invoicing (`account.group_account_invoice`) < Administrator (`account.group_account_manager`) |
| Employees (HR) | Officer (`hr.group_hr_user`) < Administrator (`hr.group_hr_manager`) |
| Point of Sale | User (`point_of_sale.group_pos_user`) < Administrator (`point_of_sale.group_pos_manager`) |
| Helpdesk | Own tickets < Team tickets < User (all tickets) < Manager (`helpdesk_mgmt.group_helpdesk_manager`) |
| Purchase | User < Administrator (`purchase.group_purchase_manager`) |
| Inventory | User < Administrator (`stock.group_stock_manager`) |
| Payroll | Officer < Manager (`payroll.group_payroll_manager`) |
| Any other installed application | its own groups, found automatically (`ncollection.permission.profile`, discovered levels) |

Full bookkeeping (`account.group_account_user`) and read-only accounting (`account.group_account_readonly`) are features
Odoo keeps outside its level list; the roles Accountant and Reports Viewer give them.

## 3. Defaults (unchanged by this release except where noted)

| Application | Every Owner (Owner role) | The workspace's first account (created with the database) | Everyone else |
|---|---|---|---|
| Sales | All documents | Administrator (from Odoo) | by role |
| Accounting | full bookkeeping; **not** Administrator | Administrator (from Odoo) | by role |
| Employees (HR) | Officer | Administrator (from Odoo) | by role |
| Point of Sale | **none** | Administrator (from Odoo) | none |
| Helpdesk | **none** | Manager (from the module) | none |
| Purchase | Administrator | Administrator | by role |
| Inventory | Administrator | Administrator | by role |
| Payroll | Officer: opens Payroll for the employees assigned to them (new in this release: REQ-007) | Manager | none |
| Project, Timesheets | **none**, given on the screen of section 4 | Administrator (from Odoo) | by role |
| Closing (loans, tax returns, working files) | with full bookkeeping (`account.group_account_user`); lock dates, fiscal years and reminder levels need the Accounting Administrator | all | read with accounting read-only |
| Export, product creation | yes (new in this release: REQ-001) | yes | by role |
| Any other application | none, unless the Owner role says so (`docs/ROLE_MATRIX.md`) | usually Administrator (from Odoo) | none |

"By role" = the standard roles of Settings > Roles & Permissions (Sales User, Sales Manager, Accountant, ...).

## 4. The screen

Settings > Users & Access > **Application Permissions**: one row per person and application, opened on the Owners. It
shows the level held now and where it comes from:

* **Role**: a role the person holds brings it (the Owner role included);
* **Given here**: given to this person on this screen (or as a permission profile);
* **Another permission given**: a level given for another application brings it (Payroll Manager brings Employees
  Administrator);
* **Held directly**: for example by the workspace's first account. It is shown and never removed here.

Choosing a level gives that level, on top of what the person's roles already bring; clearing it takes back what was given
here, and nothing else. A level lower than what a role brings changes nothing, so it is refused with that explanation.
The platform administrator uses the same engine from Tenant > Users & Access (roles, now including Point of Sale and
Helpdesk).

## 5. What an Owner should know

* Giving somebody an administrator level of an application lets them change that application's configuration, for
  example journals and taxes for Accounting. Prefer the lowest level that does the work.
* **Payroll Manager brings Employees Administrator**: Odoo lets only an HR administrator read wages, and computing a
  payslip reads them. That is why an additional Owner gets Payroll Officer, not Manager, by default.
* **The Administrator level also opens that application's section in General Settings.** An additional Owner without it does
  not see, for example, the Accounting or Sales section, and cannot save its fields.
* An Owner can give a level to any person of the workspace, themself included: the Owner decides who does what in their own
  company. The change is in the audit log with their name.
