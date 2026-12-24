# A-Cube sandbox execution pack (UAE e-invoicing)

**First real run: 2026-12-22, A-Cube UAE sandbox**, two test companies, platform account (§1b). Results in §3a. The repository's own tests
still run against a scripted server built from A-Cube's published contract (OpenAPI sha256
`2b3d6859bd99b05cbb655fe69f0c822864c9280040ae32971ba5a5c9aff2d2ab`, read on 2026-12-22): they are not evidence of provider
compatibility. Background: `UAE_EINVOICING.md` §9a (no duplicates, corrections), §9f (adapter).

## 1. What we need from outside (the blocker)

| Input | Who supplies it | Where it goes |
|---|---|---|
| An A-Cube account with the **UAE sandbox** enabled (the MAIN account). A-Cube's Quick Start: *"Create a free sandbox account"*; if its token does not open the UAE API, their support enables it | the owner, with A-Cube | stays with the operator; **never** entered in a tenant |
| Two sandbox legal entities, **A** and **B**, with different TINs of our choice (10 digits, starting with 1) | operator, §1a | company TIN / TRN of two separate test tenants |
| Two **sub-accounts**, one linked to A only, one to B only | operator, §1a | credentials `email`, `password` of each tenant's provider |
| Two webhook tokens, 32+ random characters, different | operator, generated locally | credential `webhook_token`, and the webhook's `authToken` |
| A public HTTPS address that reaches each test tenant's callback (a tunnel) | operator | the webhook's `target` |

Rules:
* Never give a tenant the main account, and never use `accessAllDocuments`: such a login sees other customers' documents. The adapter
  refuses a login that lists any legal entity other than its company's own, but it **cannot detect `accessAllDocuments`**.
* Credentials are typed by the operator into *Set a credential* (write-only, encrypted). Never in chat, git, logs or evidence.
* Sandbox only. The adapter refuses the production host unless the server sets `NC_ACUBE_ALLOW_PRODUCTION=1`; leave it unset.
* Synthetic documents only: no real customer, no real TIN.
* The test tenants are thrown away afterwards. A provider that has submitted one document can never change from sandbox to production: a
  document accepted by a sandbox was never issued, and production would truthfully not know it.

**A login to another system is not A-Cube access.** In particular the KWN credentials do not open A-Cube: the only logins that work are the
main account created at A-Cube and the sub-accounts created under it.

## 1a. Onboarding, in order

From A-Cube's published Quick Start, *Authentication*, *Onboarding Legal Entity* and *Sub-accounts* pages (read 2026-12-20). The owner does
O1; the operator does the rest. Nothing here costs money or touches a real fiscal system: EmaraTax is simulated and the FTA side is its test
environment.

| ID | Do | Where | Done when |
|---|---|---|---|
| O1 | Create the free sandbox account (the MAIN account) with a company mailbox that the owner controls; accept A-Cube's terms | `https://dashboard.acubeapi.com/` | you can sign in to the **sandbox** dashboard |
| O2 | Check that the account opens the UAE API. `POST https://common.api.acubeapi.com/login` with `{"email", "password", "environment": "sandbox"}` (without `environment` the token is for **production**), then `GET https://ae-sandbox.api.acubeapi.com/legal-entities` with it | operator's own machine | HTTP 200. On 401 / 403 ask A-Cube support to enable the UAE API for the account |
| O3 | Choose TIN A and TIN B: 10 digits, starting with 1, different, synthetic. **Not** starting with 1404 (verification fails), 1204 (a company without a TRN), 1405 (EmaraTax refuses), 1406 (stays pending): A-Cube uses these to simulate faults | — | written in the run sheet |
| O4 | Reserve both: *United Arab Emirates > Legal entities > New legal entity*, or `POST /legal-entities {"tin": "…"}`. A reservation lasts 7 days | sandbox dashboard | status *Reserved* |
| O5 | *Simulate onboarding* for each: TIN, any e-mail, *Verify*, tick, *Confirm and continue*, within 5 minutes | sandbox dashboard | status *Active*; note the `uuid` and the `enabledCapabilities` (invoice, credit note, self-billing, MLS) |
| O6 | One sub-account per entity: `POST /legal-entities/{uuid}/sub-accounts {"email", "password"}`: 10+ characters with upper and lower case, a digit and one of `!@#$%^&*`; two different mailboxes. **Never** a user configuration with full visibility | MAIN account's token | login O2 with each sub-account works, and `GET /invoices` is 200 |
| O7 | In each test tenant set the company's TIN to A (or B), a TRN that starts with it, and the rest of the UAE master data; then the provider and its three credentials (§2, 5) | NCollection | the configuration form's readiness list is clear |
| O8 | Webhooks (§2, 6), only if a public address exists; polling needs none | MAIN account's token | an event reaches the tenant, or "polling only" is recorded |

**Credentials, complete list.** Per tenant, typed into *Set a credential*: `email` and `password` (the sub-account), `webhook_token` (32+ random
characters, ours). On the server: `NC_EINVOICE_SECRET_KEY`, `NC_EINVOICE_VALIDATOR_TOKEN`. Kept by the operator, never in NCollection: the MAIN
account. No API key, certificate or client id exists in the published contract.

## 1b. The platform account (owner's decision, 2026-12-22)

One main A-Cube account serves every company; sub-accounts are only for people. The provider field *A-Cube account* says which model applies:

| Account | Login | Who decides what the company may touch |
|---|---|---|
| **Platform account** (default) | a file on the server, `NC_ACUBE_ACCOUNT_FILE_SANDBOX` / `_PRODUCTION`; never in a tenant database, never shown | the server: `NC_ACUBE_BINDINGS_FILE_*` names, per database, its `database.uuid` and per company id the TIN and legal entity uuids: `{"<db>": {"uuid": "…", "companies": {"<id>": {"tin": "…", "entities": ["…"]}}}}`. A reused database name or a TIN typed by a second company matches nothing. No assignment, no call. Delete the row when a tenant is deleted. The pair is verified with A-Cube, and every document read must carry that uuid |
| **Own A-Cube account** | the tenant's write-only encrypted credentials | A-Cube: only a sub-account, or an account with this one legal entity, is accepted |

**On a hosted platform the assignment is made on screen**: *Management > E-Invoicing Test Companies* lists the sandbox legal entities; the
tenant form, *Modules > A-Cube Sandbox*, has *Link*, *Check connection* and *Unlink* (platform administrators on the tenant's allow-list).
Linking prepares the workspace through `ncollection.admin.service` (identity, own invoice numbers, tax map, provider on the sandbox, one
sample customer and product) and writes that tenant's line in the bindings file; a workspace with posted documents, its own tax number or
another provider is refused. The platform container needs `NC_ACUBE_BINDINGS_FILE_SANDBOX` and write access to its folder. The login is
still typed on the server; after a restart emptied that memory, type it and press *Check connection*, which writes the line again.

The private test stack and the login (its owner types it; nothing is echoed, logged or stored on disk):

    NC_ACUBE_SANDBOX_TENANTS=acubesba=<TIN A>,acubesbb=<TIN B> NC_OCA_DIR=<oca> scripts/dev/acube_sandbox_env.sh up
    NC_SB_ODOO=nc_acube_odoo NC_SB_DB=nc_acube_db scripts/dev/einvoice_sandbox_setup.sh <TIN A> <TIN B>
    docker exec -it nc_acube_odoo python3 /opt/nc-dev/acube_sandbox_login.py

Webhooks of the platform account are account-wide: a tenant's address is also told ids of other customers' documents. Nothing about them is
kept in that tenant, not even that an event came. Polling needs no webhook.

A temporary public address for webhook tests (the owner's approval each time): `scripts/dev/acube_webhook_tunnel.sh up`, then `down`. Two exact
POST paths get through; the tunnel can reach neither Odoo nor any service of the PC, and the script refuses to open it unless that is proven.

## 2. Local preparation

**One command makes both companies** (databases `acubesba` and `acubesbb`, synthetic identities, UAE books, tax maps, one product, each other
as trading partner, provider on *Sandbox*); it calls no network, holds no credential and can be run again:

    scripts/dev/einvoice_sandbox_setup.sh <TIN A> <TIN B>      # the TINs of O3; prints what is OK and what is still TODO
    scripts/dev/einvoice_sandbox_setup.sh clean                # drops those two databases, and only if they carry its marker

It does items 1 and 5 below, except the credentials. Rehearsed on 2026-12-20 with the official validator and the real job runner: an invoice
and a credit note made in A passed the official rules and became drafts in B. Only A-Cube's delivery between them was done by hand.

1. Two scratch tenants (two databases) with `ncollection_uae_einvoicing` and `ncollection_uae_einvoicing_acube`; UAE books, tax map, one
   goods product with an HS code, one service.
2. `.env`: `NC_EINVOICE_SECRET_KEY` and `NC_EINVOICE_VALIDATOR_TOKEN` (32+ characters each).
3. Validators: `make einvoice-validator-build`, `make einvoice-validator-up`, `make einvoice-validator-sb-up`,
   `make einvoice-validator-check`.
4. Runner: `docker compose -f docker-compose.yml -f docker-compose.dev.yml -f docker-compose.einvoice-runner.yml up -d einvoice-runner`.
5. Provider in each tenant: adapter *A-Cube*, environment *Sandbox*, the three credentials.
6. Webhooks, registered by the operator with the MAIN account (sub-accounts cannot), one per event and tenant:
   `POST /event-destinations` with `delivery: webhook`, `authType: header`, `authKey: X-NC-Webhook-Token`, `authToken: <token>`,
   `target: https://<tenant>/ncollection/einvoice/callback/<provider id>`, for the events `invoice.outbound`, `credit_note.outbound`,
   `invoice.inbound`, `credit_note.inbound`. If A-Cube cannot limit a webhook to one legal entity, a tenant is also told ids that are not
   its own: the engine drops them without a trace (S13 checks this). Polling alone is enough when no
   webhook is possible.

## 3. Steps

`HARD STOP`: if it fails, stop the campaign; the design must change first.

| ID | Action | Pass |
|---|---|---|
| S01 | *Refresh status* / first submission logs in with A's sub-account | one login; no secret in the Odoo log |
| S02 | Put the MAIN account's login in a third, empty test tenant and submit | refused, configuration error, **nothing sent** |
| S03 | A → B: tax invoice 380, Prepare, Generate XML, Validate, Submit | `asp_accepted`; provider id stored |
| **S04** | **HARD STOP.** Read `/source` of S03 and compare `cbc:UUID` with the e-invoice's UUID | identical |
| **S05** | **HARD STOP.** Cut the network after the POST left, then let the runner continue | recovered by lookup; A-Cube lists **one** document |
| S06 | Kill the runner during a send; start it again | as S05 |
| S07 | Let S03 run on: polls and webhook | exchange `delivered`, then MLS `accepted`; time of each recorded |
| S08 | TDD: *Refresh status* when available | *Tax data document available*, digest stored. *Accepted by the FTA (stated by the ASP)* only when `reportingStatus` says so |
| S09 | Partial tax credit note 381 for S03 | accepted, delivered, `BillingReference` correct |
| S10 | Provoke an MLS rejection (ask A-Cube how its sandbox simulates one) | *Rejected*; *Correct and resubmit* gives revision 2 with a new UUID; revision 1 unchanged |
| S11 | Provoke a delivery failure | *Provider is retrying*; no second document from us |
| S12 | B → A: invoice and credit note | one intake each in A, DRAFT bill / refund; nothing in another tenant |
| S13 | Isolation: from A ask for a document id of B; send A's callback an id of B, and a wrong token | nothing stored; 401 for the wrong token |
| S13b | Record the HTTP status A-Cube gives A for B's document (403 or 404) | nothing stored either way. 404 ends quietly; a 403 is read as a credentials problem and asked again, so if that is the answer the adapter needs a rule for it |
| S14 | More than 100 inbound documents, some arriving during the poll | every one recorded exactly once |
| S15 | 480, 81, 389, 261, an export, a deemed supply | accepted; predefined endpoints end as *Not exchanged (no buyer on the network)* |
| S16 | A burst that meets the rate limit | `Retry-After` respected; no document lost or doubled |
| S17 | *Create Evidence Package* in both tenants, then verify it | no problem reported |

## 3a. Results of 2026-12-22 (sandbox)

| Step | Result | Seen |
|---|---|---|
| S01 | PASS | login 200; each company reads only its own legal entity (uuid + TIN confirmed by A-Cube) |
| S03, S07, S12 | PASS | 380, 381, 480, 81, 389, 261 in both directions: accepted, delivered, positive MLS; each arrived in the other company as a draft |
| **S04** | **PASS** | `/source` returns our XML byte for byte, `cbc:UUID` included |
| **S05** | **PASS** | answer of the POST dropped on our side: recovered by lookup, no second POST, one document at A-Cube |
| S08 | PASS | TDD archived for every document; it names our UUID. The FTA's answer: §3b |
| S09 | PASS | partial 381 |
| S13, S13b | PASS | the shared login gets HTTP 200 for the other company's document; the adapter refuses it (`not-ours`). An unknown id is 404 |
| S15 | PASS | export to a predefined endpoint and a deemed supply end *Not exchanged (no buyer on the network)* |
| wrong XML | PASS | not XML / no document type: 400; a broken rule: 422 with the rule code. *Correct and resubmit* gave revision 2, accepted |
| spoiled token | PASS | 401, one new login, same call repeated |
| S06 | PASS | §3b |
| S10, S11, S14, S16, S17 | NOT RUN | S10 / S11: no documented way to provoke them |
| Webhook delivery by A-Cube | PASS | §3b |

Facts the documentation does not state:
* **A-Cube refuses a repeated `cbc:UUID`**: HTTP 409, its text names the first document. The adapter reads 409 as "look it up".
* The sandbox invents a VAT TRN that does **not** start with the TIN. Nothing may derive one from the other.
* A buyer TIN nobody registered is still reported `delivered`; its MLS had not arrived minutes later.
* The recipient's copy has its own A-Cube uuid and its own TDD.
* `POST /legal-entities/{uuid}/sync` answers 204. No rate-limit header was seen.

## 3b. Final acceptance matrix (hardened code, 2026-12-22)

**REAL** = A-Cube was contacted and its answer checked. **SIMULATED** = our code against a scripted provider or a controlled fault; never a
provider result. **LOCAL** = the running sandbox companies, without A-Cube. **OPEN** = not done.

| Area | Evidence | State |
|---|---|---|
| Six document types, both directions, MLS, TDD | §3a; invoices and credit notes both ways repeated with the hardened code | REAL (81, 480, 389, 261: earlier code) |
| Twelve scenarios: deemed supply, free zone, margin, summary, continuous, agent, e-commerce, zero-rated, out of scope, mixed, USD, fils | all accepted; 11 delivered; deemed supply is report-only | REAL |
| Webhooks sent by A-Cube: `invoice.*`, `credit_note.*` (out and in), `legal_entity.synchronized`, `tax_data_document.outbound`, `message_level_status.inbound` | about 500 per company. Each company logged only its own; all others left no trace | REAL |
| Repeated events | our answer withheld for six events: A-Cube sent them again 5 minutes later, counted as repeats, nothing changed | REAL |
| Events out of order | the repeats arrived after newer states; no state moved back | REAL |
| Incoming document fetched because of a webhook, no scheduled polling | bill created within seconds | REAL |
| A missed webhook | document found by the poll | REAL |
| Workers killed during three sends | each looked up, then sent: ONE document per number at A-Cube | REAL |
| Six users press *Submit* together | one accepted, five told it was already submitted; one document | REAL |
| Volume: 25 invoices at once | 21 accepted within a minute, all delivered; none lost or doubled; never throttled | REAL |
| Revoked token | 401, one new login, same call repeated | REAL |
| Another company's document id, outgoing and incoming | A-Cube answers 200, the adapter refuses it (`not-ours`) | REAL |
| Another company's TIN or entity uuid, a changed TIN, a reused database name | refused, no call | LOCAL |
| Two companies in one database | every stored e-invoicing model that held data: not found by search, refused by id | LOCAL |
| Public address | 23 probes: only the two callback paths got through, 401 without the token | LOCAL (through the real tunnel) |
| Roles: Owner downloads XML and TDD; invoicing clerk and strangers refused | HTTP and record access | LOCAL |
| Screens as Tenant Owner, English and Arabic: connection check, statuses, webhook log, *Process again* | seen | LOCAL |
| 429 and `Retry-After` | tests. The sandbox was never seen to throttle and is not provoked | SIMULATED |
| MLS rejection, delivery failure, FTA rejection | tests only: no documented way to provoke them | SIMULATED |
| More than 100 incoming documents during one poll; evidence package of a tenant with sandbox documents | tests only | SIMULATED |

Seen on the way:
* `reportingStatus` was `accepted` for every sent document. It is the sandbox's **simulated** tax authority.
* The registrations' tokens can be read back by anyone with the account login (`GET /event-destinations`).
* Webhooks go to every registered address of the account, whichever company the document belongs to.
* Name lookups of A-Cube's login host failed now and then on the test PC. The job waited and ran again; nothing was lost.
* All 14 registrations were deleted afterwards (list empty) and the public address answers no more.

## 3c. The last two scenarios (release candidate `c3024a08`, 2026-12-23)

REAL, polling only, webhooks off.

| Scenario | Seen | State |
|---|---|---|
| Buyer VAT number A-Cube must refuse, corrected and sent again | 422, rule `ibr-132-ae`, no document made. *Correct and resubmit* gave revision 2 with a new UUID; the first is kept as superseded. Accepted, delivered, positive MLS; it arrived at the buyer as a bill | PASS |
| Tax data document retrieved | archived for both accepted invoices; it names our UUID, the VAT number we sent and the total, and its sha256 equals the stored reference | PASS |
| Buyer VAT number with a valid format that is **not the buyer's** | accepted, delivered, `reported` | FINDING |

* The first scenario was malformed on the wire only: our own validation stops such a number before anything is sent.
* **A-Cube's sandbox checks the format of a buyer's VAT number, not its owner.** Whether production does is not known (question 9). Until then
  a wrong but well-formed number is caught only by whoever enters or checks the customer.
* `reported` is again the sandbox's simulated tax authority, not proof of FTA reporting.

## 4. Evidence

Kept outside git: `sandbox-evidence/<date>-<run id>/manifest.json` with, per step: time, tenant, document type and number, our UUID, the
provider id, the provider status exactly as returned, the HTTP status, the result (`PASS`, `FAIL`, `NOT TESTABLE IN SANDBOX`) and the
sha256 of each file. Keep full XML only for S04, S09, S12 and failures. Never capture passwords, tokens, `Authorization` headers or full
request dumps. A case the sandbox cannot produce is `NOT TESTABLE IN SANDBOX`, never passed.

## 5. Questions for A-Cube

1. Is `cbc:UUID` returned unchanged by `/source`? (S04)
2. How soon does a created document appear in the list? We wait 15 minutes before believing that it does not exist. (S05)
3. Is there an idempotency key, or a planned one? What does a repeated POST of the same XML answer?
4. How is a negative Message Level Status or a delivery failure simulated? Only onboarding faults are documented. (S10, S11)
5. Can a webhook be limited to one legal entity? (S13)
6. ANSWERED 2026-12-22: `reportingStatus` states the FTA's outcome. Still open: is a refused TDD made again, and how are we told?
7. After a negative MLS, must the corrected document have a new invoice number, or may it keep the number with a new UUID? (S10)
8. Rate limits, and the production onboarding steps per customer.
9. Does production check that a buyer's VAT number belongs to that buyer? The sandbox accepted another number of valid format. (§3c)

An answer that differs from the published contract is recorded as received and reopens the matching row of `UAE_EINVOICING.md` §9f.3.

## 6. After the sandbox, before production

All steps passed or explained · an Arabic review of the compliance terms by a native reviewer · a UAE tax adviser's sign-off of the open
questions (`UAE_EINVOICING.md` §13) · validators, runner, keys and alerting deployed (§9g) · the `/queue_job/` edge block · upgrade
rehearsal on a copy of each production database · the owner's written approval, tenant by tenant.
