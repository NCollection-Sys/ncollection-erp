# A-Cube sandbox execution pack (UAE e-invoicing)

**NOTHING in this file has been executed against A-Cube.** Every A-Cube test in the repository runs against a scripted server built from
A-Cube's published contract (OpenAPI sha256 `6fc749b538fc32577caa6f6e9fcd8f0218720d7ae706ceffd272c9fb32b17ec6`, read 2026-12-19).
Mocked tests are not evidence of provider compatibility. Background: `UAE_EINVOICING.md` §9a (no duplicates, corrections), §9f (adapter).

## 1. What we need from outside (the blocker)

| Input | Who supplies it | Where it goes |
|---|---|---|
| An A-Cube account with the **UAE / Peppol sandbox** enabled (the MAIN account) | the owner, with A-Cube | stays with the operator; **never** entered in a tenant |
| Two sandbox legal entities, **A** and **B**, with different test TINs (A-Cube confirms which TINs its sandbox accepts) | operator: `POST /legal-entities {tin}`, then *Simulate onboarding* in A-Cube's dashboard | company TIN / TRN of two separate test tenants |
| Two **sub-accounts**, one linked to A only, one to B only | operator: `POST /legal-entities/{uuid}/sub-accounts {email, password}` | credentials `email`, `password` of each tenant's provider |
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

## 2. Local preparation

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
   its own: the engine looks them up with the tenant's own login and drops them (S13 checks this). Polling alone is enough when no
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
| S08 | TDD: *Refresh status* when available | *Tax data document available*, digest stored; **not** "Reported to FTA" |
| S09 | Partial tax credit note 381 for S03 | accepted, delivered, `BillingReference` correct |
| S10 | Provoke an MLS rejection (ask A-Cube how its sandbox simulates one) | *Rejected*; *Correct and resubmit* gives revision 2 with a new UUID; revision 1 unchanged |
| S11 | Provoke a delivery failure | *Provider is retrying*; no second document from us |
| S12 | B → A: invoice and credit note | one intake each in A, DRAFT bill / refund; nothing in another tenant |
| S13 | Isolation: from A ask for a document id of B; send A's callback an id of B, and a wrong token | nothing stored; 401 for the wrong token |
| S13b | Record the HTTP status A-Cube gives A for B's document (403 or 404) | nothing stored either way. 404 ends quietly; a 403 is read as a credentials problem and asked again, so if that is the answer the adapter needs a rule for it |
| S14 | More than 100 inbound documents, some arriving during the poll | every one recorded exactly once |
| S15 | 480, 81, 389, 261, an export, a deemed supply | accepted; predefined endpoints end as *Reported only* |
| S16 | A burst that meets the rate limit | `Retry-After` respected; no document lost or doubled |
| S17 | *Create Evidence Package* in both tenants, then verify it | no problem reported |

## 4. Evidence

Kept outside git: `sandbox-evidence/<date>-<run id>/manifest.json` with, per step: time, tenant, document type and number, our UUID, the
provider id, the provider status exactly as returned, the HTTP status, the result (`PASS`, `FAIL`, `NOT TESTABLE IN SANDBOX`) and the
sha256 of each file. Keep full XML only for S04, S09, S12 and failures. Never capture passwords, tokens, `Authorization` headers or full
request dumps. A case the sandbox cannot produce is `NOT TESTABLE IN SANDBOX`, never passed.

## 5. Questions for A-Cube

1. Is `cbc:UUID` returned unchanged by `/source`? (S04)
2. How soon does a created document appear in the list? We wait 15 minutes before believing that it does not exist. (S05)
3. Is there an idempotency key, or a planned one? What does a repeated POST of the same XML answer?
4. Which test TINs does the sandbox accept, and how is a rejection or delivery failure simulated? (S10, S11)
5. Can a webhook be limited to one legal entity? (S13)
6. Does any field or event confirm that the FTA accepted the TDD? Without it we never show *Reported to FTA*.
7. After a negative MLS, must the corrected document have a new invoice number, or may it keep the number with a new UUID? (S10)
8. Rate limits, and the production onboarding steps per customer.

An answer that differs from the published contract is recorded as received and reopens the matching row of `UAE_EINVOICING.md` §9f.3.

## 6. After the sandbox, before production

All steps passed or explained · an Arabic review of the compliance terms by a native reviewer · a UAE tax adviser's sign-off of the open
questions (`UAE_EINVOICING.md` §13) · validators, runner, keys and alerting deployed (§9g) · the `/queue_job/` edge block · upgrade
rehearsal on a copy of each production database · the owner's written approval, tenant by tenant.
