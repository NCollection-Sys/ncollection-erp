# Construction (`ncollection_construction`)

One application for contracting companies, the same code on Balance Cloud and Atlas Core. One module, one launcher tile, one
plan entry. It creates no invoice, payment, stock or accounting engine: money is Odoo's `account.move` and `account.payment`,
goods are Odoo's `stock.move`, costs are Odoo's analytic lines.

| Read | For |
|---|---|
| `construction/GUIDE_EN.md` · `construction/GUIDE_AR.md` | using it, and setting it up |
| `construction/ROLES.md` | the 12 roles, who prepares and who approves |
| `construction/DECISIONS.md` | what was decided and why; what still needs an accountant or the owner |
| `construction/matrix.csv` | the 74 requirements: acceptance rule, test, status |
| `construction/CHECKPOINT.md` | what was run, on which commit, with which result |
| `construction/HANDOVER.md` | install, upgrade, rollback, risks, deployment recommendation |

## What it depends on

Declared: `project_account`, `account`, `mail`, `portal`, `ncollection_core`, `ncollection_branding`, `ncollection_account_core`.
**Entitlement impact:** installing Construction installs Project and Invoicing. The platform's existing rule licenses the
dependency closure of a sold module, so a plan that names only Construction also opens the Project and Invoicing screens.
Nothing else is opened.

Used only while installed, never installed by it: Purchase + Inventory (material requests, site store, issues), Sales and CRM
(the source of a contract), Timesheets (reported as an estimate, never added to actual cost), Payroll (its posted entries count
through their analytic distribution). Each is looked up in the registry; the application was tested without them.

No OCA module and no third-party code was added.

## Screens added in 19.0.1.2.0

Dashboard (the first page), measurement by quantity or percentage with previous / to date / remaining, a certificate from a
measurement, one invoice for several certificates, corrections, *Completed* contracts, the recovery of each advance, the kind of each
change on a variation, named users of a contract, the portal (`/my/construction`), and prints in the system's own document design and
Arabic font. Two switches in Construction settings: one open document per contract (off), progress on the invoice lines (on).

## Added in 19.0.1.3.0

* **Contracts > Guarantees and Insurance** (also on the contract and the project): bank guarantees and policies, with a reminder before the end (D28).
* **Execution > Site Updates**: the site diary, on Odoo's project updates (D29).

## Rules the server keeps

- `state` and every stored read-only field are refused in `create` / `write` for a user, also through `default_*` context keys.
- A document that left draft is frozen with its lines. A correction is a rejection, a new revision or a linked reversal.
- With *Separate construction duties* on (off by default, owner decision 2026-12-29), nobody approves what they prepared.
- A balance (work item, contract, custody, certificate) is spent under a row lock that makes a concurrent spender retry and
  read the new balance; one posting event per document, purpose and version is unique in the database.
- Every document belongs to one company and one project. Users see the projects they are members of, inside their companies.
- Prices, resources, estimates and costs are field groups; a report or an export the user may not see is refused by the server.
- No tax rate, retention rate or account is assumed: an accountant prepares an accounting policy and somebody else approves it.

## Touchpoints outside the module

| File | Change | When Construction is absent |
|---|---|---|
| `ncollection_core/models/ir_ui_menu.py`, `license_enforcement.py` | an application that is a tenant's only licence for a native module does not leave that module's data blocked, and the reverse | same result as before (core tests) |
| `ncollection_branding/static/src/scss/app_shell.scss` | the report page is listed in the shared scroll contract | an unused selector |
| `ncollection_audit/models/audit_rule.py`, `audit_policy.py` | Construction documents are recorded by the native audit path, never by an auditlog rule, which changed entered amounts | same rules and policies as before |
| `ncollection_core/tests/test_settings_coverage.py` | test only: the provisioned Owner holds Odoo's Project administration, as `base.user_admin` does | same result |
| `ncollection_branding/i18n/ar.po` | Arabic for stamp-mode selections of the new printed documents | unused references |
| `.github/workflows/ci.yml`, `CLAUDE.md`, `TESTING_STRATEGY.md` | registration, counts | - |
