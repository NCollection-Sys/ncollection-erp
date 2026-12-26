# Several UAE e-invoicing providers: evidence

Record of what was measured on 2026-12-25 on the Odoo build production runs (`19.0-20261015`), on throwaway local
databases with synthetic companies. Design and rules: `UAE_EINVOICING_PROVIDERS.md`. Nothing here was pushed or deployed;
no real provider was contacted.

## Verdicts

| Where | Verdict | Why |
|---|---|---|
| Stand-in providers | **PASS** | every rule is exercised with stand-ins that keep everything they receive |
| A-Cube sandbox | **not run with this code** | last accepted run: 2026-12-22, with the one-provider engine |
| DocFlow sandbox | **not run, blocked** | no account; seven questions to DocFlow are open (`UAE_EINVOICING_PROVIDERS.md` §4) |
| Production | **NO-GO for every provider** | needs the two sandbox runs and each company's own appointment |

## Acceptance list and what proves it

| Requirement | Proof |
|---|---|
| Different providers at the same time, in one database | `test_two_companies_use_two_providers_at_once` |
| Different providers across tenants | token and key are separate per database: `test_a_token_serves_one_database_connection_and_credential`; a copied database sends nothing: `test_a_copy_of_the_database_sends_nothing` |
| Switch A to B and back | `test_from_one_provider_to_another_and_back`, `test_a_company_changes_to_docflow_and_its_old_documents_stay_where_they_are` |
| Stale jobs | `test_a_job_of_the_old_connection_never_sends`, `test_what_an_ended_connection_never_sent_is_not_restarted` |
| Credential rotation | `test_the_account_of_a_used_connection_is_fixed_and_its_password_is_not`, `test_another_account_is_checked_and_approved_again` |
| Two activations at once, switch during a send, six workers, process killed after acceptance | `scripts/dev/einvoice_routing_concurrency.py`, real PostgreSQL connections |
| Duplicate and forged callbacks | `test_transport_hardening.py`, `TestAcubeWebhookHttp`, the DocFlow callback tests |
| Wrong company | `test_a_connection_of_another_company_is_out_of_reach`, `test_the_company_behind_the_login_is_proven_before_anything_else` |
| Sandbox and production kept apart | `test_a_sandbox_is_not_read_any_more_once_production_is_used`, `test_production_needs_the_servers_own_switch` |
| Unknown outcome | `test_an_unknown_outcome_holds_the_change`, `test_an_answer_lost_for_good_waits_for_a_person`, `test_one_negative_answer_is_no_proof` |
| Old credit note | `test_a_credit_note_of_a_document_sent_elsewhere_is_confirmed_by_a_person`, `test_a_corrected_credit_note_still_names_its_invoice` |
| Received twice | `TestInboundDuplicates`, `test_two_documents_under_one_number_are_decided_by_a_manager` |
| Authority answer late or missing | `TestMonitor`, `test_no_status_is_translated_into_a_fact_it_does_not_prove` |
| Upgrade | `TestLegacyAdoption`, and the rehearsal below |

## Upgrade rehearsal

Five companies written by the earlier code (9 submissions), upgraded, and the migration run a second time:

| Company as it was | Becomes |
|---|---|
| normal use | in use, generation 1 |
| answers lost | in use, generation 1, its unknown documents still unknown |
| documents of two environments | set aside, sends nothing, its numbers stay taken |
| no provider chosen | being prepared |
| verified, never used | in use, generation 1 |

E-invoices, submissions, attempts, archived files, journal items and invoice totals: identical before, after the first and
after the second run. The second run changed no route, event or binding.

## Browser

Chromium-based browser on the upgraded copy, English and Arabic (RTL): activation administrator, Owner, restricted user. The
Owner and the restricted user were refused, by direct calls, to approve, activate, drain, withdraw, write the state, add the
administrator right to themselves, and read another company's connection. No page error, no overflow on a phone.

## Independent reviews

Security, tenant isolation, accounting and architecture. No path was found that sends twice or through the wrong
connection. Five high findings and the medium ones were fixed, each with a test.

## Results on the final code

| Check | Result |
|---|---|
| E-invoicing engine, A-Cube, DocFlow | 891 tests, 0 failed |
| Platform (`ncollection_saas`) | 647 tests, 0 failed |
| All other modules | 3544 tests: 8 failed in the first run. One was real (labels without Arabic), fixed and rerun. Seven were page loads over the 12 s test limit while the machine ran several suites; the 19 tests of those classes passed alone, unchanged |
| Real PostgreSQL concurrency | all cases passed; no document reached a provider twice |
| Upgrade, twice | same data |
| Backup, upgrade, restore, earlier code | the restored data is the same and the earlier version (19.0.1.11.0) opens it |
| flake8, invariants, role matrix, document counts, skips, architecture guard | pass |
| pylint-odoo | 284 findings here against a baseline of 205, on `develop` as well: the change adds none |
| `make verify-all` (combined release) | every suite passes; in the browser suite the 13 `owner_directive` specs need a prepared company that this suite does not create, so they were run apart, see below |

The engine tests were run again after the last change (Arabic labels): 891 tests, 0 failed.

### The combined release

This work was merged with the Construction module, the new sign-in page and the sidebar icons, and everything was run again on
a database installed the way CI installs it:

| Check | Result |
|---|---|
| Tests during installation | 13 tests, 0 failed |
| Tests after installation, in five groups | 5262 tests: one error, a page load over the 12 s limit while the machine ran two suites. Its whole module passed again alone, unchanged: 220 tests, 0 failed |
| Browser suite | 104 passed and 11 skipped; one more passed on its second try and then twice in a row alone |
| Browser: the 13 `owner_directive` specs | 13 passed. In the first run 8 failed: 7 because the prepared company was incomplete, one on an aborted page load under load |
| Browser: the 8 UAE e-invoicing specs | 8 passed. Two of them first met the sign-in rate limit (10 a minute, unchanged by this work) and passed after a pause |
| Upgrade of copies of live databases | 18 databases of both platforms, restored from their backup and upgraded: 0 errors; postings, balances, permissions, contacts, stock, files, audit seals and e-invoices identical. The connections that were in use came over as in use, generation 1, with every submission |
