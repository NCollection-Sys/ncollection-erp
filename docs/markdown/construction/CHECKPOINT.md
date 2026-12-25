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
| the commit that holds this file | three pylint-odoo remarks (two class extensions merged, one return value), this page |

All 74 requirements of the register are implemented and have a test (`matrix.csv`). None is accepted by the business yet.

## Runs

Production image `odoo@sha256:0765626…`, PostgreSQL 16, private stack, synthetic data.

| Check | Result |
|---|---|
| All 47 modules with their tests, Construction installed, audit trail on, database with its files (`84bdfd35`) | 5164 tests, 0 failed, 0 errors; 1 skipped, and it is on the project's list of expected skips |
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
| flake8, invariants, role matrix, doc counts, architecture guard | clean on `84bdfd35` |
| pylint-odoo | Construction adds no finding. The project's gate itself is red: 284 findings against its limit of 205, the same 284 on `7f95cb18` without this work |
| `make verify-all` | **not done** |

## Large contract, 2000 items

| Step | Seconds |
|---|---|
| Contract approved | 5.1 |
| Measurement approved | 4.1 |
| Certificate loaded | 4.4 (over 6 minutes before, not finished) |
| Certificate approved | 7.5 |
| Draft invoice of 2000 lines | 18.2 (inside `account.move` creation; not profiled further) |
| BOQ report | 0.5 |

One run on a busy desktop computer: an order of magnitude, not a benchmark.

## Reviews

Two independent read-only reviews, four passes each. The last pass covered up to `3c661868` and found two serious defects: history
imported after revenue counted it twice, and a released entry could be posted again. Both, and the smaller ones, are fixed in
`84bdfd35` with tests that passed. Those last fixes were written after the pass, so no reviewer has seen them.

Limits that stay:

- The audit trail records the changes of Construction documents, but never the value of a field that only some roles may read (claimed
  amount, advance, deduction amount, expected project value).
- The tax on the release of retention waits for the accountant (`DECISIONS.md`).

## Next

1. (done) The Construction tests again on this code: 350 with the audit, branding, settings, engine-boundary and cheque tests, 0 failed.
2. `verify-all` in a sealed box, then the large-contract timing on a workspace with the audit trail.
3. Arabic screenshots and sample PDFs again: the last set was taken before the Arabic terms were loaded.
4. The handover to the owner.
