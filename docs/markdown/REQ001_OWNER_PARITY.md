# REQ-001: tenant Owner compared with Platform Admin → Enter Company

Measured 2026-12-23 on a workspace with every application installed: two users of the same database, one with the Owner
role only (an additional Owner), one with the groups an Enter Company session gets (`ncollection.platform.entry`: the
Owner role + `base.group_system` + the platform groups). For every model that a menu opens as a list, the rights the
server really applies (`has_access`: read, write, create, delete), Export (`base.group_allow_export` + read) and the
entries of the Actions / Print menus were compared.

**Result: 197 list models. 121 are identical in every respect; every list an Owner can read, an Owner can export.**
No business document differs: contacts, customers, vendors, invoices, bills, payments, journal entries, products,
quotations, sales orders, RFQs, purchase orders, transfers, stock, employees, mailings and mailing contacts.

## What differs, and why

| Area | Owner | Enter Company | Reason |
|---|---|---|---|
| Point of Sale: shop configuration and dashboard | no access | read, write | Owner decision of 2026-12-22: Point of Sale rights are given per person in Application Permissions |
| Payment providers, payment methods | none / read | full | Hold credentials of payment companies: Odoo's system administrator only |
| Currencies, countries, industries, languages | read | full | Shared reference data of the database; the Owner changes the main currency and the languages in Settings |
| Companies, users (list of Odoo) | read | full | The Owner uses Settings > Edit Company and Users & Access, where every change is checked and audited |
| Users: Change Password, reset, two-factor entries of the Actions menu | absent | present | Users & Access has its own reset with a forced change (`WORKSPACE_AND_TENANT_ADMINISTRATION.md`) |
| Audit log rules and policy | read | write | Nobody inside the company may switch off or alter its own audit |
| Date ranges, decimal precision, sequences, activity types and plans, digests | read or none | full | Technical configuration of Odoo |
| Settings > Technical (actions, views, access rights, record rules, scheduled actions, parameters, mail queue, logs) | read or none | full | Would amount to unrestricted database access; the directive forbids giving it to make a button appear |
| Contacts: Privacy Lookup; mail / SMS templates: Reset | absent | present | Odoo offers them to the system administrator only |
| Discussion channels, ratings, posted letters: delete | no delete | delete | Odoo keeps deletion of conversation history to the administrator |
| Management, Reseller | no access | full | The platform itself, on the platform database only |

Menus: the Owner sees the Settings application of the workspace, the platform administrator sees Odoo's own; both open the
same complete settings form (`TENANT_SETTINGS_COVERAGE.md`). An additional Owner sees the settings sections General
Settings, Purchase, Inventory and Email Marketing. The section of any other application (Sales, CRM, Accounting, Employees,
Point of Sale, Payroll, Manufacturing, Project, ...) appears once that person holds the Administrator level of that
application (Settings > Users & Access > Application Permissions); the workspace's first account holds them from the start.
That is Odoo's own rule for each section and follows from the owner decision of 2026-12-22. Reserved to the platform
administrator in any case: the calendar connectors (they install a module), the two colours of Odoo's system e-mails,
portal API keys, and the buttons Manage API Keys, Update Mail Layout and Review All Templates.

Tests: `ncollection_core/tests/test_roles.py`, `test_app_permission.py`, `test_tenant_owner_least_privilege.py`.
