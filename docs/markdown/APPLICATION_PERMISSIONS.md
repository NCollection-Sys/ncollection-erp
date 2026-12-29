# Application permissions: who may do what in each application, and who decides

Owner decision of **2026-12-29** (replaces the one of 2026-12-22): **every company starts with full rights in every
application it has.** Every Owner holds the top level of each installed application; everybody else gets rights by role or on
the screen of section 4. Technical and platform rights stay out (rule 4).

## 1. The rule

1. A right is always a REAL Odoo access group. Its access rows (`ir.model.access`) and record rules decide; the screen
   only shows and changes which groups a person holds. There is no second permission engine and no stored copy.
2. Installing an application gives its top level to the Owners (`hooks.ROLE_IMPLICATIONS`, on every registry load) and
   nothing to anybody else.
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

## 3. Defaults

| Application | Every Owner | Everyone else |
|---|---|---|
| Sales, Accounting, Employees, Time Off, Attendances, Expenses, Recruitment, Purchase, Inventory, Manufacturing, Project, Timesheets, Point of Sale, Fleet, Live Chat, Helpdesk, Email Marketing, Dashboards, Construction, Payroll | the application's top level | by role |
| Export, product creation, contact deletion | yes | by role |
| Audit log rules, job queue, access rights, system branding, e-invoicing service accounts | no: technical or platform | no |

"By role" = the standard roles of Settings > Roles & Permissions (Sales User, Sales Manager, Accountant, ...).
`test_roles.py::test_the_owner_holds_the_top_level_of_every_application` fails when an application is missing here.

**A second person who approves** is a choice of the company, off at the start: *Payroll > Configuration > Payroll Settings >
Who approves* and *Construction > Configuration > Controls*.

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
  payslip reads them. So every Owner sees the wages of the company. Give the Owner role only to people who may.
* **The Administrator level also opens that application's section in General Settings.**
* An Owner can give a level to any person of the workspace, themself included: the Owner decides who does what in their own
  company. The change is in the audit log with their name.
