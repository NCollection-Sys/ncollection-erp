# Construction: handover

Local work only. Nothing was pushed, merged or deployed. What was run, on which commit and with which result is in
`CHECKPOINT.md`; this page says how to use it.

## What is delivered

| Part | Where |
|---|---|
| The application | `custom_addons/ncollection_construction/` (one module, one tile, one plan entry) |
| Changes outside it | listed in `../CONSTRUCTION.md`, "Touchpoints outside the module" |
| Guides, English and Arabic | `GUIDE_EN.md`, `GUIDE_AR.md` |
| Roles and approvals | `ROLES.md` |
| Decisions, and the questions still open | `DECISIONS.md` |
| The 74 requirements with their tests | `matrix.csv` |
| Import templates | inside the application: *Configuration > Import > Download the template*, one per kind |
| Concurrency proof | `evidence/race.mjs` (local, synthetic database only) |

## Install

1. Deploy the code to **both** the web service and the provisioning runner, with the same addons path. A runner without the module
   refuses the job before it touches a database.
2. Upgrade the platform database first (`ncollection_subscription`, `ncollection_saas` only if the release changes them), then
   check the release gate, as in `../RUNBOOK_RELEASE_UPGRADE.md`.
3. Add *Construction* to a plan or to one tenant. The platform installs it in that tenant. It brings Project and Invoicing with it,
   and the tenant's plan then also opens those two applications.
4. In the tenant: give people their Construction roles (nobody gets one by installing), then the accounting policy, its approval,
   and the approval steps. Until the policy is approved no invoice, custody or expense can be made.

## Upgrade

`-u ncollection_construction` on that database only. Never `-u all`. The module has no migration script: the changes since the first
version add columns and never rewrite one that holds data.

## Rollback

- **Before the upgrade:** take the database and its filestore together.
- **Code problem after the upgrade:** restore both and redeploy the previous code, together. Never run the previous code on an
  upgraded database: the release gate stops only a database that is *behind* the code, so nothing would warn you.
- **To switch the application off for a tenant:** remove the entitlement. The menus and the data are closed to users, nothing is
  deleted, and giving it back shows the same records. Do not uninstall the module: that deletes the construction documents, while
  their invoices and payments stay in Accounting.

## Dependencies and licences

Own code (LGPL-3 in the manifest, like the other `ncollection_*` modules) on Odoo 19 Community (LGPL-3). `openpyxl` and `xlsxwriter`
are already in the Odoo image. No OCA module and no marketplace module was added; the reviewed ones and the reasons are in
`matrix.csv` and `DECISIONS.md`. The two public reference pages were read for what a contractor needs. No text, layout, asset or code
of theirs was used.

## Accounting check to repeat with the accountant

For one project, on the same cut-off date, these must agree. The tests check revenue, retention, advances, cost
and custody against the ledger on synthetic data:

| In Construction | In Accounting |
|---|---|
| Report *Certified and paid*, net and balance | the customer invoices and vendor bills of the certificates, and what is still open on them |
| Report *Profitability*, recognised revenue | posted lines on income accounts with the project's cost centre |
| Report *Cost centre: budget against actual*, actual column | posted cost lines with the project's cost centre |
| Report *Retention and advances* | the balance of the policy's retention and advance accounts for that partner |
| Custody balance | the custody account for that holder |

## Models used

| Work | Model |
|---|---|
| Architecture, accounting, code, tests and fixes (one integrator session) | Claude Opus 5.6 |
| Independent review of accounting and concurrency | Claude Opus 5.6 |
| Independent review of the Odoo rules, and of access and isolation | Claude Sonnet 5.6 |

The instruction also allowed cheaper models for routine code. That was not done: the code came from one hand.

## Before production

These are not technical, and nobody has decided them yet:

1. An accountant approves the accounting policy: accounts, revenue method, tax of advances and of retention, foreign-currency
   contracts (`DECISIONS.md`, "Open").
2. The owner of the product accepts the requirements in `matrix.csv`. Every row says TESTED; none says ACCEPTED.
3. The owner approves the deployment and names the first tenant.

## Recommendation for both platforms

Release the same commit to Balance Cloud and Atlas Core, on one demonstration tenant each, before any customer. Atlas Core runs an older
release, so it takes the releases in between at the same time. Watch the first month's certificates with the accountant, and only
then offer it in a plan.

## Known limits

- Revenue over time is refused for a contract in a foreign currency, and cost to cost for a project with several owner contracts.
- Commitments are as of today, not as of a past date.
- Withholding tax, stamp duty and tax on the release of retention are not calculated.
- There is no offline mobile application: the screens work on a phone, with a connection.
- History (earlier certified work) is imported before the first revenue entry of a contract, never after: it would count twice.
- An entry undone from its certificate stays undone. The correction is a new certificate, never the old entry posted again.
- The name of an approval step is kept in the language of whoever approved, so an Arabic print can show an English step name.
- The audit trail leaves out the values that only some roles may read (`CHECKPOINT.md`, "Limits that stay").
- Full equality with the reference product is **not** claimed: its private screens could not be seen.
