# Owner Directive Four — Final Report

Branch `feature/owner-directive-four` (local only; base `38c693d9` = production r16). **Not pushed, not merged, not
deployed.** Every test ran on an isolated Odoo 19 dev stack on a private network (no production database, service,
backup or setting was touched). Synthetic data only.

## A. Summary

| Req | Result | Status |
|---|---|---|
| 1 Unified permissions | One screen (Roles & Permissions); installed applications discovered automatically, new ones registered; multi-application custom roles, several per user; Change roles dialog for the Owner; R14 engine reused (no second engine) | **Done** |
| 2 Invoice-line copy bug | Duplicated lines no longer disappear; RED/GREEN proof kept | **Done** |
| 3 Invoice → inventory | Independent Outgoing / Incoming modes, new companies Off, existing modes preserved (multi-company migration proven), append-only automation log | **Done** |
| 4 Payroll | OCA payroll adopted + `ncollection_payroll` (loans, advances, overtime, unpaid leave, four-eyes batches, posting, register, parameters) + UAE and Egypt localizations | **Done as software; NOT legally certified** (see F) |

## B. Commits

`56fcc55d` R3 · `ca56db18` R2 · `5e412acb` R1 · `181b4870` R2/R3 acceptance · `15f23378` R4 payroll ·
`465c29e6` lint · `106b2a7a` review fixes · `7702f7eb` doc count.

## C. Module and integration tests (fresh databases)

| Run | Result |
|---|---|
| core + invoice stock + payroll + settings coverage + permissions (`dev19cmpnew`) | **0 failed, 0 errors of 97** |
| payroll + UAE + Egypt (`dev19pay2`, before P11–P13) / after | 23/23 · 23/23 within the 97 |
| full `ncollection_core` suite, old vs new | old 65 failing (environment), new: identical set except 3 that are module-set effects — the same 2 HomeUi + 1 document-layout fail on OLD code with the same modules; settings coverage fixed |
| invoice layout | 2 `TestFieldManager` fails — **pre-existing** (same 2 fail on old code `38c693d9`) |
| OCA `payroll_account` alone | 3 upstream errors traced: they occur only inside the installing process (no general journal yet); 0 errors of 16 after install. Explicit salary journal per company. |

## D. Static gates

flake8 clean · invariants clean · role matrix clean · doc counts clean · architecture guard clean (91 files).
pylint-odoo: base commit already at 213 (> the 205 baseline, pre-existing drift); this branch adds 3, all
"OCA author missing" on the new modules (same finding as every NCollection module).

## E. Independent reviews (all findings addressed)

- **Odoo review — APPROVE.** H1 storekeeper could not validate a direct-invoice receipt (AccessError) → fixed + test.
  H2 approval fields writable by RPC → fixed + tests. Mediums fixed: discovery duplicates / silent abort / admin
  archiving / fake "discovered"; client-settable audit flag; legacy NOT NULL column; loan company + installment lock;
  noupdate documented; line-ending churn removed. Its other point — the existing R14 test "deleting a role removes
  the name, not access" — showed my delete-guard contradicted a deliberate design: **reverted**, design kept.
- **Tenant isolation — PASS** (no cross-DB / two-layer break). Platform admin, reseller and e-invoice service groups
  are now forbidden in roles.
- **Security review.** Four-eyes bypasses (loan, batch, parameter verify, context key) closed at the ORM; salary-rule
  helpers are now closures (a rule can no longer reach env / sudo through them). Note: OCA's own rule context still
  exposes ORM records to rule authors (payroll managers) — OCA design, unchanged.

## F. Payroll compliance statement

UAE gratuity and Egypt social insurance / salary tax compute the formulas in `docs/markdown/PAYROLL.md` with values
taken from **secondary** sources. Every legal value is a dated parameter shipped **unverified**; a batch using one
cannot be approved until a second payroll manager records the official source and verifies it. **No claim of legal
compliance.** Not built: WPS file, GPSSA, leave encashment, bonuses / exempt allowances, year-end settlement.

## G. Browser acceptance (saved in `evidence/screenshots`, 35 files)

12/12 specs pass (English LTR + Arabic RTL): unified permissions as Owner and restricted user; invoice-line copy;
invoice-stock settings + automatic and warehouse workflows + valuation + log + permissions (stable on 2 reruns);
payroll loan / batch four-eyes / posting / register / ordinary-employee refusal.

## H. Migration and data safety

Permission upgrade: user–group links and assignments byte-identical before/after (md5). Stock modes: 4 companies
keep their exact mode. Payroll is new (nothing to migrate). Legacy column kept as the pre-upgrade record.

## I. Not done — needs the Owner

1. **Main-local rehearsal:** local Docker was not running on this PC; not done.
2. **Production-copy rehearsal:** needs a copy of production data on the rehearsal server (`ncreh9_pg` awaits your
   approval); not done.
3. `make verify-all` (Rule 13) not run (local stack down).
4. Payroll parameters must be verified by a payroll specialist before any live use.

## J. Next decision

Push / PR / deploy only on your explicit approval. Odoo 20 exchange-rate decision (A / B / C) still open.
