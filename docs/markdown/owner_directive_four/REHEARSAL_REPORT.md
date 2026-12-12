# Owner Directive Four — Isolated Production-Copy Rehearsal

Date 2026-12-12. Branch `feature/owner-directive-four` at the commit that adds this report (code under test `854715b6` +
the Arabic-name fix found here). **Not pushed, not merged, not deployed. Production untouched.**

## 0. What this proves, and what it does not

| Proven | NOT proven |
|---|---|
| Every production database, **as it was at 2026-12-10 09:59 UTC (release r15, `150d9004`)**, upgrades to this branch with 0 errors, and its financial, stock, permission and audit data stay identical | That today's production data (now at r16, `38c693d9`, plus 2 days of activity) behaves the same. **Migration compatibility, not current-production parity.** |
| r15 → branch includes everything r16 changed (r16 touched the same modules) | The r16 → branch step on its own (r16 is already on production; no r16 copy exists) |
| | Multi-company migration on real data: every copy has ONE company (proven on 4 companies in dev, see FINAL_REPORT §H) |

## 1. Source and safeguards

- Source: `/root/nc-backups/pre-release-r16` (read only, never altered). `SHA256SUMS`: **39/39 OK** (14 dumps, 14
  filestores, 11 manifest/config files). Commit recorded in the backup: `150d9004` for both platforms.
- **14 databases, not 15** (my earlier "15" was wrong): Balance Cloud 7 + Atlas Core 7 = all 14 active production
  databases recorded in the release memory (BC 7, Atlas 7 incl. nivera).
- Egyptian frozen archives (`/root/nc-backups/egypt-archive-20261203`, `andalus-exports-…`, `hasan-exports-…`) are a
  different folder: **not restored, not upgraded, not opened.**
- Target: `ncreh9_pg` only (internal network `ncreh9_net`, no published port). New names `od4<bc|ac><db>`; the runner
  refuses any existing name. The 10 older rehearsal databases are untouched (still listed, no writes).
- Isolation: restore → repo kill switch (`scripts/upgrade/neutralize_copy.sql`: crons off and not due, triggers removed,
  queue jobs cancelled, mail and fetchmail servers off, outgoing mail cancelled) **before any Odoo process opened the
  copy**; Odoo processes with `max_cron_threads=0`, SMTP pointed at 127.0.0.1:1, no outside route. Kill switch re-run
  after the upgrade and after each test run. Odoo's own `odoo neutralize` ran on all 14 AFTER the upgrade (my first
  invocation had the sub-command in the wrong place; stated, not hidden). Active crons after every step: **0**.
- OCA: production's own checkout mounted read-only (exact production pins) + OCA `payroll` `29747b3`.
- Upgrade: `-u ncollection_core,ncollection_invoice_stock,ncollection_stock_barcode,ncollection_account_invoice_layout`
  (the modules changed since `150d9004`); never `-u all`.

## 2. Database by database

Data identical = journal items (row digest of id / debit / credit / account / reconciled), posted totals per company,
partial reconciliations, stock quants and moves, user↔group links (digest), users, companies, partners, audit log
(digest), invoice amount audit, stored attachments. Files = every stored attachment found in the restored filestore.

| Backup | Copy | Installed modules | Upgrade | Errors / tracebacks / not loaded / drift | Data identical | Files missing | Posted lines (Dr = Cr) | Stock mode |
|---|---|---|---|---|---|---|---|---|
| bc_balancecloud (platform) | od4bcbalancecloud | 188 | rc 0 | 0/0/0/0 | yes | 0 of 552 | 28: 27,370.00 = 27,370.00 | off → off/off |
| bc_ahmed | od4bcahmed | 155 | rc 0 | 0/0/0/0 | yes | 0 of 513 | 337: 276,705.02 = 276,705.02 | off → off/off |
| bc_alayham | od4bcalayham | 155 | rc 0 | 0/0/0/0 | yes | 0 of 484 | 6: 210.00 = 210.00 | off → off/off |
| bc_andalus | od4bcandalus | 149 | rc 0 | 0/0/0/0 | yes | 0 of 495 | 32: 16,373.00 = 16,373.00 | off → off/off |
| bc_first | od4bcfirst | 155 | rc 0 | 0/0/0/0 | yes | 0 of 481 | 0 | off → off/off |
| bc_fresh | od4bcfresh | 149 | rc 0 | 0/0/0/0 | yes | 0 of 481 | 0 | off → off/off |
| bc_testsyria | od4bctestsyria | 148 | rc 0 | 0/0/0/0 | yes | 0 of 483 | 0 | off → off/off |
| ac_atlas-core (platform) | od4acatlascore | 188 | rc 0 | 0/0/0/0 | yes | 0 of 588 | 0 | off → off/off |
| ac_ahmed | od4acahmed | 149 | rc 0 | 0/0/0/0 | yes | 0 of 481 | 0 | off → off/off |
| ac_andalus (Egypt, re-keyed) | od4acandalus | 149 | rc 0 | 0/0/0/0 | yes | 0 of 484 | 0 | off → off/off |
| ac_fresh | od4acfresh | 159 | rc 0 | 0/0/0/0 | yes | 0 of 1,849 | 0 | off → off/off |
| ac_hasan (Egypt, reset) | od4achasan | 149 | rc 0 | 0/0/0/0 | yes | 0 of 489 | 15: 94,280.00 = 94,280.00 | off → off/off |
| ac_nivera | od4acnivera | 154 | rc 0 | 0/0/0/0 | yes | 0 of 495 | 2: 2,700.00 = 2,700.00 | off → off/off |
| ac_sys | od4acsys | 149 | rc 0 | 0/0/0/0 | yes | 0 of 478 | 0 | off → off/off |

Installed-module count is unchanged on every copy (the upgrade installs nothing new; Payroll is never installed by an
upgrade — it needs a plan entitlement, §4).

## 3. Functional tests on real data

| Copy | What | Result |
|---|---|---|
| od4bcahmed (largest BC ledger) | install Payroll + UAE + Egypt; tests of payroll ×3, invoice stock, unified permissions, invoice layout (incl. the line-copy fix) | **0 failed, 0 errors of 186** |
| od4achasan (Egyptian tenant) | same | **0 failed, 0 errors of 186**; ledger, reconciliations, stock identical after install + tests |
| od4acnivera | fresh Payroll install | rc 0, 0 errors; Arabic names correct |
| od4bcahmed, browser (English + Arabic) | loan four-eyes; batch submit, self-approval refused, approve, confirm + post; register; plain employee refused; application tour (launcher, 5 menus, payslips, payslip, journal entry, batches, settings, loans, parameters, register, employee, roles) | tour 2/2, Arabic workflow 1/1, plain employee 1/1. English workflow: 1 assertion, **not a defect** (below) |

The English workflow expected a LOAN deduction of −600 and got −1,800: my first (failed) run had left 2 extra approved
loans for the same synthetic employee. The database shows the engine was right — that payslip took one 600 installment
from each of the 3 loans due, the Arabic payslip took the 4th, every loan has exactly 1 of 2 installments paid, none
twice.

Screenshots (synthetic employees only; the tenant's company name is visible): `evidence/rehearsal/*.png`. Logs and
before/after metrics: `evidence/rehearsal/out/`.

## 4. Findings

1. **Fixed here — Arabic app name after a fresh install.** Installing several modules at once let OCA's Arabic file win:
   the tile read "الأجور". `ncollection_payroll` now renames the root menu and OCA's (noupdate) privilege after every
   translation load, only while they still carry OCA's value; level names are refreshed too (`ncollection_core`).
   Proven on a fresh install (od4acnivera) and an upgrade (od4bcahmed): "الرواتب", "الرواتب: المدير", "الرواتب: موظف".
   Tests: payroll P14, core test_13.
2. **By design, needs an operating step — Payroll follows the plan.** On a real tenant Payroll was hidden (Ring 1) and its
   models refused (Ring 2: "`hr.payslip.input` is not included in your NCollection plan") until the tenant is entitled.
   That is the licence architecture working. To offer Payroll, the platform adds `ncollection_payroll` (and
   `ncollection_payroll_uae` / `_egypt` where relevant) as a per-tenant added module or to a plan; the dependency
   closure then licenses OCA `payroll`, HR, Attendances, Time Off. On the copy this was emulated by adding the three names
   to the copy's allowed list (what config-sync would push). **Not yet proven end-to-end through the platform's own
   tenant form + config-sync.**
3. **Not a defect — a tenant Owner cannot read `ir.model.data`** (least privilege, Option A); the tour no longer needs it.
4. Pre-existing, unchanged: invoice-layout `TestFieldManager` ×2, HomeUi ×3 fail on old code too (FINAL_REPORT §C).

## 5. Security

No production connection or write; backups read only; copies not reachable from outside (internal network, SSH tunnel to
127.0.0.1 only). A test password was set on two copies' users (admin of od4bcahmed + synthetic payroll users), never on
production. Confidentiality (plain employee refused every payroll read) and company rules held on real data.

## 6. Left in place (owner decides)

The 14 `od4*` copies, volume `od4reh_fs` and `/opt/nc20/reh4` stay on the rehearsal server for inspection; the rehearsal
web server was stopped. Removing them is a separate decision.
