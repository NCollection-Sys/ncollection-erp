# Construction: checkpoint

2026-12-25. Branch `feature/construction-management`, from `7f95cb18`. Local only: nothing pushed, merged or deployed.

| Commit | What |
|---|---|
| `946b3d40` | first complete slice (19.0.1.0.0) |
| `9b8be837` | acceptance register, Arabic, totals per side |
| `18495d3c` | findings of the two reviews (19.0.1.1.0) |
| `e6854164` | last review points, large-BOQ speed, suspension test |
| `3c661868` | entered amounts and the engine boundary on a workspace that has every module |
| `84bdfd35` | findings of the third review: an undone entry stays undone, no history after revenue |
| `2ceb12bd` | three pylint-odoo remarks (two class extensions merged, one return value), blank percentages without a base |
| `79ce316e` | findings of the last review: the entry that undid another can be neither detached nor deleted |
| `543b14f1` | local merge of `develop` (`a1a6d4cc`, the new Home tiles) |

All 74 requirements of the register are implemented and have a test (`matrix.csv`). None is accepted by the business yet.

## Runs

Production image `odoo@sha256:0765626…`, PostgreSQL 16, private stack, synthetic data.

| Check | Result |
|---|---|
| All 47 modules with their tests, Construction installed, audit trail on, database with its files (`84bdfd35`) | 5164 tests, 0 failed, 0 errors; 1 skipped, and it is on the project's list of expected skips |
| Merged code (`543b14f1`), all 47 modules installed: the Construction, audit, stock, branding, settings, Home, engine-boundary and cheque tests | 363 tests, 0 failed, 0 errors, 0 skipped |
| Same regression, first run (`e6854164`) | 5 failed: 3 were Construction defects (page scroll, an Arabic term, the engine boundary) and are fixed; 1 fails on `7f95cb18` without Construction (test fixture, fixed); 1 came from a database copy without its files |
| Two simultaneous users (`evidence/race.mjs`, 7 cases) | 7 of 7, on `84bdfd35` |
| Activation on an existing workspace | installed; no user and no role received a Construction right |
| Targeted upgrade 19.0.1.0.0 to 19.0.1.1.0 | every count and sum unchanged |
| Upgrade killed while writing, then run again | nothing half-written; the retry finished with the same figures |
| Database backup, damage, restore | restored figures equal the backup (database only, no filestore) |
| Rollback to the previous version | figures equal the state before the upgrade; the previous code runs on it |
| Construction first, Purchase and Inventory later | installs; 7 material tests passed |
| Runner without the module | the platform's preflight names the missing module; with the module it finds no problem |
| Two workspaces on one server | a session of one reads only its own |
| flake8, invariants, role matrix, doc counts, architecture guard | clean on `543b14f1` |
| pylint-odoo | Construction adds no finding. The project's gate itself is red: 284 findings against its limit of 205, the same 284 on `7f95cb18` without this work |
| `verify-all`, each suite by its own target in a sealed box (`2ceb12bd`) | routing, provisioning, config-sync, cron starvation, cron scope, financial bootstrap and upgrade passed. **The browser suite ended red as shipped**: 104 passed, 13 failed, 1 passed on its second try, 11 skipped. See below |

### The browser suite of `verify-all`

- **13 failed** (`e2e/tests/owner_directive`): they stop at "Cannot navigate to invalid URL" before reaching the product. They need a base
  URL and a prepared tenant that `verify-all` does not set up. The files are the same as on `7f95cb18`. Run on a synthetic tenant with
  every module and Construction, **all 13 passed**: 11 at once, and the 2 payroll tours after the synthetic administrator was given the
  payroll right they assume. `verify-all` itself stays red on them until the project gives them a tenant.
- **1 unstable** (title of the SaaS Summary page after "back", Arabic): then 8 of 8 without a retry. Not explained further.
- **11 skipped, so not proven here**: 8 for UAE e-invoicing (they need its own server and records) and 3 page-scroll cases whose page
  is not on the fixture tenant. The scroll rules of the Construction pages are checked by `TestAppShellScroll`, on the style file and not in a browser.

## Large contract, 2000 items

| Step | Without the audit trail | With the audit trail |
|---|---|---|
| Contract approved | 5.1 s | 3.3 s |
| Measurement approved | 4.1 s | 3.0 s |
| Certificate loaded | 4.4 s (over 6 minutes before, not finished) | 3.0 s |
| Certificate approved | 7.5 s | 5.1 s |
| Draft invoice of 2000 lines | 18.2 s (inside `account.move` creation; not profiled further) | 17.9 s |
| BOQ report | 0.5 s | 0.4 s |

One run each on a desktop computer, the first while it was busy: an order of magnitude, not a benchmark. The audit trail costs too little
to show in it.

## Reviews

Two independent read-only reviews, four passes each, covered up to `3c661868`. The last of them found two serious defects: history
imported after revenue counted it twice, and a released entry could be posted again. Both, and the smaller ones, are fixed in
`84bdfd35` with tests that passed.

A third reviewer then read those fixes (`3c661868` to `2ceb12bd`): nothing critical or high. One medium: with a direct call to the
server, someone with invoicing rights could detach or delete the entry that undid another, and the undone one counted again. It is
closed in `79ce316e`; its test fails on the old code and passes on the new. Three small remarks are fixed too. No reviewer has read
`79ce316e` itself.

Limits that stay:

- The audit trail records the changes of Construction documents, but never the value of a field that only some roles may read (claimed
  amount, advance, deduction amount, expected project value).
- The tax on the release of retention waits for the accountant (`DECISIONS.md`).

## Next

Nothing technical is open on this branch. What remains is not ours to decide: the accountant's approval, the owner's acceptance and the
deployment (`HANDOVER.md`, "Before production"). Before a release the branch takes the newer commits of `develop`, and the checks above
run again on the result: `verify-all` and the 5164 tests ran before the last fix and the merge, and only the 363 ran after them.

## Second round, 19.0.1.2.0 (2026-12-29)

Branch `feature/construction-phase-2`, from the payroll work. Local only: nothing pushed, merged or deployed. What was built and why:
`DECISIONS.md`, D21 to D27.

| Check | Result |
|---|---|
| The whole Construction suite, two databases | 209 tests, 0 failed, 0 errors; the 32 contract, certificate and report tests again after the last change to a print, 0 failed |
| Access rights, roles, settings, licensing and plan-change tests of the platform | 88 tests, 0 failed, 0 errors |
| Upgrade 19.0.1.1.0 to 19.0.1.2.0 on a database with approved work | states, accepted and certified quantities and the certificate amount unchanged; approved sheets got the figures they were signed with |
| Prints in Arabic, system design and the boxed layout | looked at: contract, certificate, measurement, variation, one report; only the system's document font is embedded |
| Dashboard, contract, measurement, certificate and portal in a browser, Arabic; the portal also at phone width | looked at; a measurement was sent from the portal and arrived for review |
| flake8, invariants, doc counts, role matrix, architecture guard | clean |

Found while testing and fixed: Odoo checks that a project and its customer share a company only when Sales is installed, so the module
now checks it itself; the reason field of a portal variation request was not drawn; *1,800* typed on the portal was read as 1.8.

Not run for this round: `verify-all`, the tests of the other modules, two simultaneous users, an independent review.
