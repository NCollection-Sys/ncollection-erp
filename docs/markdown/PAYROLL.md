# Payroll (Community)

Owner directive four, requirement 4. Status: **built and tested on synthetic data; not legally certified.**

## 1. Decision: ADOPT OCA payroll, build the gaps natively

Odoo's own Payroll is Enterprise-only and is not used (no Enterprise code). OCA `payroll` (LGPL-3,
`OCA/payroll` 19.0, pinned `29747b30` in `repos.yml`) owns the payslip engine: structures, salary
rules, contracts (`hr.version`), payslips, batches, and through `payroll_account` the salary journal
entry. NCollection adds what OCA lacks, in three modules:

| Module | Adds |
|---|---|
| `ncollection_payroll` | base structure and categories as data, allowances on the contract, loans and salary advances, overtime from attendance, unpaid leave from time off, batch four-eyes approval, per-company salary journal, Payroll Register, dated legal parameters |
| `ncollection_payroll_uae` | end-of-service gratuity (Federal Decree-Law 33/2021, Art. 51) |
| `ncollection_payroll_egypt` | social insurance (Law 148/2019) and salary income tax (Law 91/2005 as amended by Law 7/2024) |

No Odoo core and no OCA file is modified; everything is `_inherit`. The same three modules are the
unit to port to Odoo 20 once OCA payroll has a 20.0 branch.

## 2. The three `payroll_account` test errors (resolved: environment, not posting)

Upstream at the pin, with **no NCollection module** installed (database `dev19q`):
`-i payroll,payroll_account --test-tags` gives `0 failed, 3 error(s) of 43 tests` —
`test_00_hr_payslip`, `test_action_payslip_cancel_reverses_move_when_hash_restricted`,
`test_hr_payslip_no_accounts`, each `NotNullViolation` on `hr_payslip.journal_id`.

- Same database, same code, tests re-run after the install finished: `0 failed, 0 error(s) of 16 tests`.
- Outside tests, `hr.payslip.default_get(['journal_id'])` returns a journal and the test's own
  payslip creation succeeds.

Cause: the salary journal default is "the first general journal". While the tests run inside the
installing process the company has no general journal yet, the default is empty and the column is
NOT NULL. A tenant always has its chart (general journals) before payroll is installed, so posting is
not affected. **Mitigation:** `res.company.nc_payroll_journal_id` sets the journal explicitly on every
payslip; nothing relies on that default.

Second upstream defect found while building: `hr.payslip.action_payslip_done` is not multi-record
safe (it reads `self.prevent_compute_on_confirm`). NCollection confirms payslips one by one.
Evidence: `docs/markdown/owner_directive_four/evidence/payroll_account_test_errors.txt`.

## 2a. Payroll is its own application

Payroll (Arabic: **الرواتب**) is a top-level app in the launcher and the sidebar, with its own icon (OCA's root menu
`payroll.payroll_menu_root`). Menus: Employee Payslips, Payslips Batches, Loans and Advances, Payroll Register,
Configuration (structures, rules, categories, Payroll Parameters, Settings). It holds NO employee record of its own:
payslips, loans and contracts point at the Employees app's `hr.employee` / `hr.version`; overtime is read from
Attendances, unpaid days from Time Off, and confirmation posts a normal `account.move` on the company's salary journal.
OCA ships the Arabic app name "الأجور"; `ncollection_payroll` re-declares the root menu and translates it "الرواتب".
Like every new Arabic term, an EXISTING database shows it only after the release's translation reload step
(`-u` alone keeps the old translation). Its two access levels (Payroll: Officer / Manager) are discovered automatically
by Roles & Permissions; their names are not yet translated to Arabic (they come from OCA's English group names).
Screenshots: `owner_directive_four/evidence/screenshots/payroll_app_*` (English and Arabic).

## 3. Workflow

Employee → contract (`hr.version`: wage, allowances, structure) → payslip or batch → **Compute**
(inputs refreshed from real records) → batch **Submit for approval** → **Approve** (a payroll
manager who is not the submitter; refused while any parameter used is unverified) → **Confirm
payslips and post** (OCA `payroll_account` posts the salary entry in the company's salary journal).

Inputs filled automatically on every Compute:

| Input | Source |
|---|---|
| `LOAN` / `ADVANCE` | unpaid installments of approved loans / advances due by the period end |
| `OVERTIME_HOURS` / `OVERTIME_NIGHT_HOURS` / `OVERTIME_REST_HOURS` | `validated_overtime_hours` of the employee's attendances in the period, split (§3a) |
| `BONUS` / `DEDUCTION` | running bonuses and deductions due by the period end (§3b) |
| `SICK_DAYS` | validated time off of a type marked "Sick leave paid by tiers", calendar days inside the period (§3c) |
| `UNPAID_DAYS` | validated time off of an unpaid leave type, pro rata to the part inside the period |

Base rules: `BASIC` (wage) · `HOUSING` / `TRANSPORT` / `OTHER_ALW` · `OVERTIME` (hours × wage / month
days / day hours × company multiplier, default 1.25) · `GROSS` · `UNPAID` (days × wage / month days) ·
`LOAN` · `ADVANCE` · `NET`. Month days (30) and day hours (8) are company settings.

**Loans:** draft → submitted → approved (manager, not the submitter; installments planned) → repaid.
An installment is reserved by the payslip that computes it, marked paid on confirmation, released if
that payslip is cancelled; it is never deducted twice. An approved loan cannot be edited or cancelled.

## 3a. Overtime kinds (phase 1, 2026-12-28)

Payroll > Configuration > Payroll Settings (payroll managers; it writes a fixed list of payroll fields of the current
company, because a tenant cannot open Odoo's own company form): rates set there (day, night, rest day, night window), or "The country's legal parameters"
(`<CC>_OT_DAY / _NIGHT / _REST / _NIGHT_FROM / _NIGHT_TO`, unverified like every other parameter, so they block approval).
Night and rest rates of 0 mean "as the normal rate": an upgraded database pays exactly what it paid before.
**Assumption:** Odoo records how many overtime hours an attendance has, not when they were; they are taken as the LAST hours
before the check-out. A rest day is a day the employee's calendar does not work, or a public holiday. A structure without the
night / rest rules pays all hours through `OVERTIME`.

## 3b. Bonuses and deductions

`ncollection.payroll.adjustment`: one time, every month, or until a total is reached; for one employee or several at once.
A payslip reserves the amount when computed, applies it when confirmed, gives it back when cancelled; a period takes a record
once. A structure without the `BONUS` / `DEDUCTION` rule is refused, never silently skipped.

## 3c. Sick leave by tiers

`<CC>_SICK_TIERS`, `<CC>_SICK_T<n>_DAYS` / `_RATE`: calendar days counted from 1 January, over all payslips of the year. The
rule `SICK` takes off the unpaid share of a day = (basic + allowances) / month days. A country without tiers pays the days in
full. `UNPAID` (unpaid leave) is unchanged: basic wage only.

## 3d. Payment

A confirmed payslip is *Not paid*, *Partly paid* or *Paid*, read from the reconciliation of its payable line, so undoing a
payment undoes the state. **Pay** opens Odoo's own payment window. When NET credits an account payments cannot settle, a
manager may mark it paid by hand (recorded; it must be removed before cancelling). **Bank file**: CSV, or the UAE **WPS** file
(`ncollection_payroll_uae`, SIF: EDR + EVP + SCR). Managers only; made from confirmed payslips; an employee without a trusted
bank account stops the file with a list of everything to correct; the batch logs the file (no figures per person).
The SIF layout follows the published guides of Emirates Islamic and Dubai Islamic Bank. **It has not been accepted by a real
bank yet**: try it with the customer's own bank before relying on it.

## 3e. Dashboard

Payroll > Dashboard: totals, what stops the next pay run (no contract, no bank account, untrusted account, missing rule
accounts, unverified parameters, expiring contracts and permits, unpaid batches ...), six months of net salaries, last
batches. An officer sees only the employees in their scope and no batch totals.

A batch with a payslip that has no figures cannot be submitted. The usual cause is a second company: OCA gives structures and
rules to ONE company, and another company does not see them.

## 3f. End of service (phase 2, 2026-12-28)

On the contract (Employee > Payroll): *By the law of the company's country* (default), *Company benefit* (days of basic
salary per year of service) or *Not entitled*. It is paid by the payslip that contains the contract end date.
**A country is data, not code.** `<CC>_EOS_TIERS`, `<CC>_EOS_T<n>_YEARS` (the last tier is open), `<CC>_EOS_T<n>_DAYS`;
optional: `_EOS_MIN_YEARS`, `_EOS_CAP_MONTHS`, `_EOS_FULL_WAGE` (1 = basic salary and allowances), and shares for a
resignation `_EOS_RESIGN_TIERS`, `_EOS_R<n>_YEARS`, `_EOS_R<n>_SHARE` (used when the departure reason is Resigned). No
parameters = no benefit by law. The UAE keeps its own formula and rule (`AE_GRATUITY`). Validated unpaid leave is not service.

## 3g. Annual leave paid out

With an *Annual leave type* in Payroll Settings, the last payslip pays the days left of it (`LEAVE_PAY`): days x wage / *leave
days in a month* (30 for calendar days, the working days of a month otherwise), on the basic salary or on salary and allowances.

## 3h. Provisions

Off by default. End of service: the growth of the benefit during the month, also before the minimum service; the first month
of a raise catches up the earlier years; the last month closes the account to what is really due. Leave: one twelfth of the
yearly days. Both are a cost of the company, never part of the net, and not printed. Payroll Settings sets the accounts: while
a provision is on, the benefit is paid out of its liability account, so it is not expensed twice.
**Employees who already work there:** book one opening entry for the amounts of *Reporting > End of Service and Leave* before
turning it on. That report shows, per employee and date, what is due, what was earned, what the payslips booked, the leave
and the loans still owed. Its "booked" column reads payslips only, not manual entries. Managers only.

## 3i. Social insurance of any country

A scheme (*Configuration > Social Insurance Schemes*) + its parameters `<code>_EE`, `_ER`, `_MIN`, `_MAX`, `_SUPPORT`,
`_SUPPORT_BELOW`. It applies to everybody, to citizens, to foreign employees, or only when chosen on the contract. The contract
may carry the registered insured wage, another scheme, or *Not insured*. Rules `INS_EE` / `INS_ER`; the structure *Monthly with
social insurance* (`NC_INS`) carries them for a country without a localization module.
**To add a country:** its scheme, its parameters with their legal source, a second manager verifies them. A second
branch of the same scheme adds 2 to its codes (`_EE2`, `_ER2`, `_MIN2`, `_MAX2`); `_FROM_YEARS` / `_TO_YEARS` limit a branch to
years of service.

## 3j. Screens

Menu order: Dashboard, Employees, Time Off, Payslips (payslips, batches, bonuses and deductions, loans), Reporting, Configuration.
The dashboard opens with this month's days, today and the closing day.
## 3k. Work times, part months, late leave (phase 3, 2026-12-28)

* **Register:** each payslip reads the work entries of its days (Odoo's own `hr.work.entry`), grouped by time type; a time type may
  carry a rate or a premium per hour / day (Configuration > Time Types; rules `EXTRA`, `PREMIUM`).
* **Part of a month** (a contract that starts, ends or changes its salary inside it; rule `PRORATA`), chosen in Payroll Settings: one
  thirtieth per day, calendar days (default), working days, or the whole month always (what a company that already paid salaries
  keeps after the upgrade).
* **Late leave** (off by default; rule `LATE_LEAVE`): unpaid or sick leave validated or refused after its month was confirmed is taken
  from, or given back on, the next payslip; a person can be told.
* Reports: Cost and Headcount, Working Days, Audit Trail (who changed what on contracts, payslips and parameters; managers only).

## 3l. Payslip and payroll journal, printed

Both print like every other document: `web.external_layout`, so the company's Configure Document Layout (letterhead, colours, tables,
the bundled Arabic / Latin font) and a row each in **Print Settings** (Payroll > Configuration, or Settings): title, logo, colours,
font, margins, language, stamp (off until somebody turns it on). *Payslip Layout* chooses the sections (days, leave balance, year to
date, employer's contributions, bank account, signatures, a closing text) with a live preview. A payslip prints in the language fixed
in Print Settings, else that of its employee. The net is written in words when the accounting service is installed.
**E-mail:** never (default), on confirmation or on payment, to the work or the private address; one PDF per employee, sent by a cron.
**Merged entry** (off by default): one entry per batch without employee names; it is paid and cancelled per batch.

## 3m. Controls and salary increase

*Configuration > Controls* (`ncollection.payroll.warning`): the checks shown on the dashboard, on the payslip and on the batch. The ones
that come with the system can be turned off or given another level, not rewritten; a manager adds their own with a filter. A payslip
changed after it was computed says so. *Employees > Salary Increase*: a percentage or an amount for several employees from a date; each
gets a new contract version, confirmed payslips do not change.

## 3n. Income tax of any country

Rule `INCOME_TAX` (structure *Monthly with social insurance and tax*) reads `<CC>_TAX_*`: yearly bands, exempt amount, more for a
spouse and children, professional expenses, a second levy, a part of the tax given back. The contract may exempt an employee or add a
yearly amount not taxed. Egypt keeps its own rule. **Shipped figures** (`data/country_data.xml`: Saudi Arabia, Kuwait, Qatar, Bahrain,
Oman, Jordan, Iraq, Lebanon, Libya, Morocco, Tunisia, Algeria) come from secondary sources, each with its source text, and are all
**unverified**: no batch using one can be approved before a second manager verifies it.
Known limits: no yearly settlement; a joiner in the middle of a month is taxed as twelve equal months; exempt allowances are not
modelled; no Lebanon income tax and no Tunisia overtime rates (sources missing or in conflict); no overtime, sick or end-of-service
figures for Iraq, Lebanon, Libya, Tunisia, Algeria; nothing for Sudan and Yemen; Morocco's seniority pay, Libya's Jihad tax and
Qatar's housing cap are not there; Bahrain's monthly wage basis from January 2027 must be reviewed.

## 3o. One person or two (since 2026-12-29)

*Payroll Settings > Who approves > A second person approves*, **off** at the start: one Payroll Manager (every Owner is one) computes,
approves and confirms, a payslip needs no batch, and a manager may verify a legal figure they entered. **On**, the four-eyes rules
of sections 4 and 5 apply. In both cases: only a Payroll Manager confirms, confirmed figures are frozen, a correction is a reversal,
who submitted and approved is recorded, and an unverified legal figure stops the confirmation; the message opens the figures, and
*Mark verified* works on several at once. A company with one entry per batch confirms from the batch only.

Two contracts of one employee never cover the same days (Odoo's rule). An employee can have several dated records, and the other
contract is on one of them: the refusal names its dates and its record, and *Open the existing contract* opens that record.

## 4. Legal parameters — never hard-coded, never silently trusted

`ncollection.payroll.parameter`: country, code, value, start date, legal source, **verified** (by,
on). A rule reads `payroll.param('CODE')`: the value in force at the payslip's end date; a missing
value is an error, never 0. Each payslip records the parameters it used. Shipped values are
**unverified** (they come from secondary summaries); a batch using one cannot be approved until a
payroll manager other than the person who entered the value records the source and marks it verified (four
eyes); changing a value clears its verification. Approval, verification and the parameters a payslip used are set by
their actions only: a direct write of those fields is refused at the ORM, and only a payroll manager confirms a payslip.

### UAE gratuity

Service < 1 year → 0; 21 days of basic wage per year for the first 5 years, 30 days per year after;
fractions pro rata (days / 365); capped at 2 years of basic wage; daily wage = basic / 30 (some
calculators use basic × 12 / 365 — to confirm). Paid on the payslip whose period contains the
contract end date (structure `NC_AE`). Validated unpaid leave is not service. **Not covered:** deductions owed by the
employee, pensions of other GCC nationals, DEWS.

**Pension of UAE citizens (GPSSA), no gratuity.** Default scheme `AE_GPSSA` (Decree-Law 57/2023: 11 % / 15 %, of which the state
pays 2.5 % below 20 000; insured wage 3 000 to 70 000). `AE_GPSSA99` (Law 7/1999: 5 % / 15 %, of which 2.5 % state) is chosen on
the contract of a citizen insured before 31 October 2023; published sources disagree on its limits. The nationality on the
employee decides, so the dashboard lists employees without one.

### Egypt

Insurable wage = the wage registered on the contract, or BASIC + ALW, clamped to [2 700, 16 700] (2026); employee 11 %,
employer 18.75 % (company contribution, not in net). **From 1 January 2027** (NOSI announcement of 22 December 2026): [3 200,
19 300], employee 11.5 %, employer 19.25 %; the totals add the announced half points to the 2026 totals, to be confirmed.
Leave paid out is not insured and is taxed once, on top of the year. Egypt has no general end-of-service benefit. Annual taxable = 12 × (gross − employee insurance) − 20 000.
Bands 0 % to 40 000, 10 % to 55 000, 15 % to 70 000, 20 % to 200 000, 22.5 % to 400 000, 25 % to
1 200 000, 27.5 % above. Phase-out: above 600 000 / 700 000 / 800 000 / 900 000 / 1 200 000 the
lowest 2 / 3 / 4 / 5 / 6 bands are taxed at the rate of the highest of them. Monthly tax = annual / 12
(structure `NC_EG`). **Not covered:** bonuses, exempt allowances, martyrs' fund levy, year-end
settlement, part-month joiners.

**Upgrades:** salary rules, structures and legal parameters are `noupdate` data so a tenant's own edits and a
manager's verification survive an upgrade. A corrected rule or parameter in a later release therefore needs its own
migration script; it never reaches an installed database by itself.

**Compliance statement:** the tests prove that the implementation computes the formulas above with
the shipped values. They do not prove the values or the formulas are the law. Before live use a
qualified payroll specialist must verify every parameter against the official text (MOHRE / UAE
Cabinet resolutions; Egyptian Tax Authority; NOSI) and mark it verified.

## 5. Security and confidentiality

- OCA groups: Payroll Officer (`payroll.group_payroll_user`), Payroll Manager. Discovered
  automatically by the unified permission screen as the application "Payroll"; a custom role can carry
  them. An ordinary employee reads no payslip, payslip line, batch, loan or parameter (ACL).
- **Officer for every Owner, Manager per person.** OCA's data makes user 2 (the first Owner) a Payroll Manager when it
  is installed; `hooks.py` takes that back at installation, so an Owner starts as Officer and Manager is given in
  Settings > Application Permissions. Workspaces that already had Payroll are not changed.
- **Salary confidentiality (security review 2026-12-12).** A Payroll Officer sees the payroll (payslips, payslip
  lines = the Payroll Register and any export, loans, installments) only of employees assigned to them on the employee
  (`Payroll officers`, set by a manager), their own, or their department's. OCA's rule also opened every employee
  WITHOUT a department to every officer; it is rewritten on every upgrade. OCA made every officer an HR
  **administrator** (all contracts); `ncollection_payroll` removes that implication and gives it to the Payroll
  Manager directly. An officer prepares inputs and loans and computes the payslips of the employees in their
  scope (the engine reads the contract dates with elevated rights after checking the officer may write the payslip; it
  refuses a contract of another employee); a MANAGER submits, and a SECOND manager approves. Allowances: payroll manager / HR manager only. Residual (Odoo core design): the
  contract `wage` stays readable by HR officers.
- **An officer cannot widen that scope** (`models/payroll_scope.py`). An officer is also an HR officer, who edits
  departments, employees, their versions and their users. An edit that would open the payroll of
  one more existing employee to the person making it is refused on every route (screen, RPC, resource). New hires, and
  changes by a Payroll Manager, an HR administrator or the workspace Owner, are not affected.
- **Approved figures are frozen (HIGH 1).** Once a batch is submitted or approved, or a payslip confirmed /
  cancelled, no write / create / unlink of its lines, inputs, worked days or calculation fields, and no recompute -
  by form, RPC, import or any context key (the module's own writes use an internal OBJECT marker a JSON client cannot
  produce). A confirmed payslip never goes straight back to draft. Correction = a manager resets the batch to draft
  (refused once a payslip is confirmed; the previous submitter / approver stay in the chatter and the fields are
  tracked), corrects, and the batch is approved again by a second manager. No payslip is confirmed outside a batch.
- **Cancel = audited reversal (HIGH 2).** Payroll managers only; the posted entry is REVERSED (never deleted) on the
  first date the lock dates allow, linked on the payslip (`Reversal entry`) and recorded in the chatter; refused
  while the salary is paid (unreconcile first). Negative tests: `tests/test_payroll_security.py` S1-S11.
- **State is action-only (independent re-review).** `state`, `move_id`, `number`, `refunded_id` and the reversal link
  are written only by Compute / Confirm / Cancel / back-to-draft (manager, from Cancelled only); a payslip is created
  as a draft. OCA **Refund** is refused (it confirms a copy outside any batch, without the second approver): the
  correction is Cancel + a new approved batch. Inputs, worked days and payslip lines carry the officer and company
  rules too.
- Approvals (loan, batch) and parameter verification check the manager group server-side, and the
  four-eyes rule (submitter ≠ approver) server-side; superuser excepted for data migration only.
- Loans and installments: global company rules; OCA ships the payslip / structure / rule company rules.
- Installment rows have no user write right; they are written only by the approval and payslip code.

**OCA setting fixed:** "Confirm payslips without recomputing" defaulted to ticked while the engine recomputed (the bare
parameter is read); unticking it could not be saved. `ncollection_payroll` sets the default to what the engine does.

## 6. Tests (synthetic data; tag `nc_payroll`)

`ncollection_payroll` P1–P10 (gross / net, overtime, unpaid leave, loan four-eyes and single
deduction, advance, cancel releases + reverses, batch four-eyes and balanced posting, parameter gate,
confidentiality, company isolation) · `ncollection_payroll_uae` AE1–AE5 · `ncollection_payroll_egypt`
EG1–EG5. Result on a fresh database: `0 failed, 0 error(s) of 20 tests`.
Phase 1 adds F1–F18 (`test_payroll_phase1.py`) and WPS W1–W6: `0 failed, 0 error(s) of 64 tests` for the three modules, on a
copy upgraded from 19.0.1.8.0.
Phases 2 and 3 add benefits (`test_payroll_benefits.py`), work times W01-W10, documents D01-D12, controls K01-K07 and countries
N01-N08: `0 failed, 0 error(s)` of 128 tests for the three modules (2026-12-28, two runs of 67 and 61 on upgraded databases).

## 7. Not built (honest list)

No air-ticket rule; WPS pays one account per employee, in AED, and no real bank has accepted the file yet; bank files of
other countries (Saudi Mudad, Qatar, Kuwait ...) are the CSV list only; no yearly tax settlement and no tax or insurance
declarations; the limits of the country figures are in §3n.

## 8. Arabic level names (owner directive five, §13, 2026-12-13)
OCA's Arabic for the two levels was "موظف" (= employee) and "المدير". `models/ir_module.py` (the existing
after-translation-load hook that already renames the application to "الرواتب") now also gives **مسؤول** (Officer) and
**مدير** (Manager), only while the record still carries OCA's value; OCA source is untouched. Roles & Permissions read
"الرواتب: مسؤول" / "الرواتب: مدير". Legal parameters are unchanged and remain UNVERIFIED (not certified). The
`ncreh9_pg` rehearsal was not run.
