# Construction: checkpoint

2026-12-25. Branch `feature/construction-management`, from `7f95cb18`. Local only: nothing pushed, merged or deployed.

| Commit | What |
|---|---|
| `946b3d40` | first complete slice (19.0.1.0.0) |
| `9b8be837` | acceptance register, Arabic, totals per side |
| `18495d3c` | findings of the two reviews (19.0.1.1.0) |
| the commit that holds this file | last review points, large-BOQ speed, suspension test |

All 74 requirements of the register are implemented and have a test (`matrix.csv`). None is accepted by the business yet.

## Runs

Production image `odoo@sha256:0765626…`, PostgreSQL 16, private stack, synthetic data.

| Check | Result |
|---|---|
| 18 Construction test classes, on the code of this commit | all passed |
| `TestSuspension` (new) | **not passed yet**: its first run failed in the test's own setup; corrected, not run again |
| Two simultaneous users (`evidence/race.mjs`, 7 cases) | 7 of 7, before the speed change |
| Activation on an existing workspace | installed; no user and no role received a Construction right |
| Targeted upgrade 19.0.1.0.0 to 19.0.1.1.0 | every count and sum unchanged |
| Upgrade killed while writing, then run again | nothing half-written; the retry finished with the same figures |
| Database backup, damage, restore | restored figures equal the backup (database only, no filestore) |
| Rollback to the previous version | figures equal the state before the upgrade; the previous code runs on it |
| Construction first, Purchase and Inventory later | installs; 7 material tests passed |
| Runner without the module | the platform's preflight names the missing module; with the module it finds no problem |
| Two workspaces on one server | a session of one reads only its own |
| flake8, invariants, role matrix, doc counts, architecture guard | clean on `18495d3c`; to repeat on this commit |
| Regression of the 46 other modules with Construction installed | **not done**: stopped when the computer's drive C filled up and Docker went down |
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

Two independent read-only reviews, three passes each. Access: every finding closed, except that the fix for a disguised record id was
written after the last pass. Accounting: every finding closed, except that the fix for an opening balance approved after the first
revenue draft was written after the last pass. Both have a test that passed.

## Next

1. Free space, start Docker, drop the throwaway test databases.
2. `TestSuspension`, `race.mjs`, the guards, then the regression of the other modules.
3. Arabic screenshots and sample PDFs again: the last set was taken before the Arabic terms were loaded.
4. `verify-all`, then the handover to the owner.
