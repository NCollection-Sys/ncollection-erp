# UAE e-invoicing: production onboarding, operation, deployment (A-Cube)

**Status: a plan. Nothing here has been executed.** Production needs the owner's written approval, tenant by tenant. What the sandbox
proved and what it could not: `UAE_EINVOICING_ACUBE_SANDBOX.md` §3a. The engine: `UAE_EINVOICING.md`.

Sources: A-Cube's guides *EmaraTax*, *Onboarding Legal Entity*, *Updating Legal Entity*, *Production* and *Webhooks* (read 2026-12-22), and
the regulatory baseline in `UAE_EINVOICING.md` §0.

## 1. Who does what

| Party | Does | Never does |
|---|---|---|
| The customer (the taxpayer) | signs in to EmaraTax, appoints A-Cube, confirms the company data | gives us, or types into the ERP, an EmaraTax or UAE PASS login |
| NCollection operator | reserves the TIN, assigns the legal entity on the server, activates the module for the tenant | appoints an ASP for the customer: only the taxpayer can |
| A-Cube (the ASP) | checks the identity, registers the company on Peppol, exchanges documents, reports tax data to the FTA | gives us the FTA's own acknowledgement: it states an outcome (`reportingStatus`), no FTA reference |
| Tenant Owner | company data, tax mapping, sending, corrections | sees the A-Cube login, or chooses which legal entity the company is |

## 2. Before the first customer (once)

1. **Contract with A-Cube.** Their guide says a sandbox account promoted to a customer gets production without further action. Get in writing:
   rate limits, support hours, the service level, webhook source addresses, how a customer leaves, and answers to
   `UAE_EINVOICING_ACUBE_SANDBOX.md` §5.
2. **Two people hold the A-Cube main account**, with the strongest sign-in A-Cube offers. It reaches every customer's documents.
3. **A separate production login file** (§4). The sandbox password is never reused.
4. **A UAE tax adviser signs off** the open questions of `UAE_EINVOICING.md` §13, and a native reviewer the Arabic compliance terms.
5. **Infrastructure** of `UAE_EINVOICING.md` §9g: validators, runner, keys, the `/queue_job/` block, alerting (§6).

## 3. One customer, in order

| # | Step | Who | Done when |
|---|---|---|---|
| 1 | Establish the customer's phase: revenue of AED 50m or more appoints an ASP by 30 Oct 2026 and implements by 1 Jan 2027; below that, 31 Mar 2027 and 1 Jul 2027 | customer, adviser | written down |
| 2 | Collect TIN, TRN, legal registration and its authority, address with emirate. The TIN is asked for, never derived from the TRN | operator | agrees with the VAT certificate |
| 3 | The tenant has Accounting and verified UAE books (`UAE_EINVOICING.md` §11) | operator | eligible in the platform |
| 4 | Reserve the TIN at A-Cube. **The reservation lasts 7 days**; 409 means another account holds it: stop and ask the customer | operator | status *Reserved* |
| 5 | **EmaraTax**: sign in (UAE PASS or EmaraTax login) → the taxable person → *E-Invoicing* → *Proceed* → *List of ASPs for onboarding* → **PLATFORM ACUBE TECHNOLOGIES L.L.C** → *Proceed to ASP* → *Yes* | **customer** | A-Cube's page opens |
| 6 | On A-Cube's page: TIN, the e-mail of the EmaraTax administrator, *Verify*, check the data, *Confirm and continue*. **Five minutes** from *Verify*; the page stays open until it finishes | **customer** | EmaraTax shows *Linked* |
| 7 | Read the legal entity: *Active*, TIN and TRN those of step 2, invoice, credit note and MLS capabilities present. *Pending* is A-Cube support's to solve | operator | uuid recorded |
| 8 | Write the assignment on the server (§4) | operator, checked by a second person | file reviewed |
| 9 | Enable the engine, then the A-Cube adapter, for this tenant only, each with a recorded reason | operator | modules installed |
| 10 | Provider: A-Cube, *Production*, platform account; **Check connection** | operator with the Owner | *Verified*, the customer's own name and TRN shown |
| 11 | Tax mapping, legal data, units and HS codes complete; validate (do not send) five of the customer's typical documents | Owner, accountant | no findings |
| 12 | **Confirm production** on the service provider (§3a). Until then nothing is sent or received | platform administrator inside the workspace | *Production confirmed*, with name and time |
| 13 | The first real document goes to a customer who agreed to receive it, with both sides watching | Owner | delivered; the buyer confirms it |
| 14 | Two weeks of daily checks (§6) | operator | no open attention item |

**Test and real documents never share a workspace.** A provider that has sent one sandbox document cannot be switched to production. A
customer who wants to practise gets a separate test workspace; its documents carry a *Test environment* banner.

### 3a. Settings of one company, all without development

| Setting (service provider form) | Default | Who |
|---|---|---|
| Environment: *Sandbox* or *Production*; platform account or own account | Sandbox | e-invoicing manager |
| *Check sent documents every (minutes)* | 15 (5 to 1440) | manager |
| *Check received documents every (minutes)* | 15 (5 to 1440) | manager |
| *Requests per minute (at most)*, own account | 0 = none set; put the contract's figure here | manager |
| `NC_ACUBE_CALLS_PER_MINUTE` on the runner, platform account: one figure for all tenants together | unset | server operator |
| *Responsible for alerts* (e-invoicing settings) | nobody | manager |
| Webhooks | **off** | activation administrator only |
| Production confirmation | **not confirmed** | activation administrator only |

**No A-Cube price, volume or limit is written in the code.** They are not agreed yet; the two limits above take the agreed figures.

**The activation administrator** (`UAE e-invoicing: activation administrator`) is a right no other group contains and no custom role can
carry. A platform administrator who entered the workspace holds it. The confirmation is refused, with the reasons, unless: the module is
in the subscription and switched on, every sales tax is mapped, the TIN is set, the server's production switch is on, the connection check
is under a day old, and A-Cube shows the legal entity *Active* with the company's own TIN and TRN. The person types the TIN and ticks that
the documents are real. The confirmation ends by itself when the environment, account, TIN or database changes. *Stop production* works at
once; documents already sent are still followed.

**Changes.** New legal data: the customer chooses *Re-verify* in EmaraTax. Leaving: *Unlink* there; the entity becomes *Inactive* and the TIN
is free. Settle every open submission first, then remove the assignment and disable the module. The archive stays for its retention period.

## 4. Credentials and authorization

* The login: a file readable only by the Odoo user, from the deployment's secret store, named by `NC_ACUBE_ACCOUNT_FILE_PRODUCTION`. Never in a
  tenant database, a compose file, git, or a chat.
* The assignment: `NC_ACUBE_BINDINGS_FILE_PRODUCTION`, per database its `database.uuid` and per company id the TIN and legal entity uuids.
  All four must match or no call is made. Write it atomically and keep a history of who changed it and why.
* **Deleting a tenant removes its row.** A database restored under its own name, with its own uuid, keeps its assignment; that is what a
  restore needs, so a copy for testing must be renamed or neutralised before it starts.
* `NC_ACUBE_ALLOW_PRODUCTION=1` only on the production server, only after §2 is complete.
* Changing the password: write the new file. Every worker uses it on its next call; nothing restarts. A refused login stops sending with
  *attention*; nothing is lost and nothing is sent twice.
* A leaked login: change it at A-Cube first, then the file, then review A-Cube's list of documents against ours for every tenant.

## 5. Polling is the operating mode; webhooks stay off

Owner's decision (2026-12-23): production starts **polling only**. Polling alone is complete, needs no public address, and is on by default.

| Situation | What happens |
|---|---|
| Sent document | read every *N* minutes for the first day, every 2 hours for a week, daily to day 45 |
| Received documents | listed every *N* minutes, all pages, with an overlap of 10 minutes against the last position |
| Checks missed (server off, network down) | the next check continues from the last position that worked; nothing is skipped |
| A read fails | 5, 10, 20 minutes ... at most 1 hour, each spread by up to 10 % so that companies do not ask together |
| 429 | everybody on that A-Cube account waits as long as A-Cube asks (at most 1 hour); no attempt of a document is used up |
| Credentials refused | the provider is asked once per hold, not once per document; the hold ends when new credentials are set |
| Many companies | each has its own share of a run; sending goes before receiving, receiving before status reads |
| The same document twice | recorded once by its A-Cube id, UUID and content |

**Webhooks are implemented, tested in the sandbox, and off.** The endpoint answers 401 to everybody until an activation administrator
switches it on for one company. Know this before doing so:

* **A-Cube does not sign its webhooks.** They carry a fixed token chosen by us. Whoever learns the token can send an event. An event is
  therefore never believed: it only makes the system look earlier, over its own authenticated connection. This is **not** cryptographic
  authentication and must not be described as such.
* **They belong to the ACCOUNT, not to a legal entity.** Every event of every customer on the platform account goes to every registered
  address. A tenant that receives them learns that some document of another company exists. The engine discards such an event without a
  trace, but each still costs a question to A-Cube.
* They are repeated for about ten hours unless answered 200.

**When webhooks are wanted: one receiver of the operator, not one address per tenant.** With one per tenant, every customer's event is sent to
every tenant. The engine keeps no trace of the others' events, but each still costs every tenant a question to A-Cube, which does not scale.
The receiver (**not built**):

* one hostname and one secret path on the platform edge, TLS, POST only, 64 KB limit, rate limit, every other path 404, no database list;
* its own random token of 32 characters or more, kept as a server secret and changed twice a year;
* it answers 200 once the event id is stored, reads the document with the platform login, finds the legal entity in the assignment file, and
  asks exactly that tenant to look. An event of an unknown entity is counted and dropped;
* it never forwards a claimed status: the tenant reads the truth itself.

## 6. Monitoring and support

**In the workspace: Accounting > E-invoicing > Monitoring.** Checked every 10 minutes and whenever it is opened. An alert exists once per
company and problem, carries a number and what to do, is given as one to-do to *Responsible for alerts*, can be taken over (*I take care of
it*), and closes itself when the cause is gone. No e-mail is sent. It names no document or party; its button opens the records under the
reader's own rights. History: 365 days.

| Alert | Opens when | Level |
|---|---|---|
| Not sent: every attempt failed | a submission ended without being accepted | act now |
| Sending stopped: a decision is needed | credentials, configuration, or an unknown outcome | act now |
| Rejected e-invoices not corrected yet | refused by A-Cube, the buyer's provider or the buyer (MLS) | act now |
| Tax data not accepted | A-Cube states `report_failed` | act now |
| Issue deadline passed / is near | 14 business days passed / 5 days left | act now / look |
| The provider refuses the credentials | 401 or 403, expired or revoked login | act now |
| The provider cannot be used as configured | wrong assignment, missing legal entity | act now |
| The provider cannot be reached | no answer for 15 minutes | look |
| Requests are limited | 429 or our own limit | look |
| Background jobs are not running / failed | a schedule did not run for 30 minutes / a job stopped with an error | act now / look |
| Received e-invoices were not checked for | no successful check for 1 hour, or 4 intervals | act now |
| Received e-invoices not fetched / waiting for review | listed but not read for 1 hour / waiting for a person | look |
| E-invoices without progress | queued, in flight or unanswered beyond its time | look |
| FTA answer later than expected | the tax authority has not answered within the first of the two times under Settings (24 hours unless changed) | refresh the status; do not send again |
| No FTA answer for much too long | the second time (72 hours unless changed) has passed | ask A-Cube whether the tax data was reported; do not send again |
| Status checks keep failing, sending is being retried, work is waiting | 3 reads / 5 attempts / 30 minutes | look |
| Sales taxes without a VAT category; the same e-invoice again | any / last 7 days | look |

The levels in the program are authoritative (`models/monitor.py`, `KINDS`). The screen also shows the last successful check, the next one,
the last answer of the provider, and says so in red when the scheduled monitoring itself stopped.

**On the platform: E-Invoicing Health.** Every hour each entitled tenant is asked for its NUMBERS: kind, level, count, last check. No
company, document, party, amount or message arrives there. One to-do per tenant when something is critical, or when three reads in a row failed.

**Outside the ERP, still the server operator's:** that the runner and validator containers are alive (their health checks), disk space, and
that the machine itself is up. A server that is down cannot raise its own alert; use the existing external uptime check.

First answer to a customer: the *Findings* tab says what to correct. *Attention* with an unknown outcome: look at A-Cube, then *Restart
submission*, which asks A-Cube first. Never create a second invoice because a status is late. A-Cube support: provider id and time, never
the XML by e-mail.

## 7. Backup and recovery

* Tenant database and filestore together, daily, off-site: the filestore holds the issued XML, which must be producible for the whole
  retention period.
* Back up the encryption key and the assignment file separately from the databases. Without the key, stored tokens must be set again;
  documents stay readable.
* After a restore to an earlier moment: keep the runner stopped, compare A-Cube's list with ours per tenant, then start it. An invoice sent
  after the backup is recognised by its UUID only if it was already prepared in the backup; otherwise the accountant enters it again **by
  hand after checking A-Cube**.
* A-Cube unreachable: documents wait and are retried for about two hours, then show *Not sent* and are restarted by a person. The legal
  deadline keeps running.

## 8. What the screens may and may not say

*Delivered* means the buyer's provider received it. *Accepted* means a positive Message Level Status. *Tax data prepared by the ASP* means
A-Cube made the Tax Data Document. **None of these says the FTA accepted the tax data.** Only *Accepted by the FTA (stated by the ASP)* does:
it is A-Cube's `reportingStatus`, shown as A-Cube's statement because we never see the FTA's own answer. *Not accepted by the FTA* means the
FTA refused it or never answered: ask A-Cube support. In the sandbox the FTA is simulated, so both statements are unproven in production.

## 9. Deployment and rollback

The release is ONE change of its own: engine, adapter, UAE localization, validators, runner. It is not combined with other work. Follow
`RUNBOOK_RELEASE_UPGRADE.md`; platform first, then tenants.

1. Merge `feature/uae-einvoicing-pint-105` into a release branch from the then current `develop`; run CI and `make verify-all` there.
2. Back up every database and filestore of the platform; test one restore.
3. Rehearse on a copy: `-u ncollection_account_localization_uae,ncollection_audit` where installed. The two e-invoicing modules are
   installed nowhere in production today (inventory of 2026-12-19; repeat it). `ncollection_saas` is upgraded on the platform database only.
4. Deploy the code to Balance Cloud, upgrade only those modules, smoke test; then Atlas Core. Frozen Egypt archives are not touched.
5. The `/queue_job/` block is a change of its own (branch `infra/nginx-queue-job-block`): `nginx_block_queue_job.sh check`, `apply`, `check`
   on the site file of each platform, one after the other. Runners call their own container (`127.0.0.1:8069`), never the edge.
6. Deploy the validators and the runner with `NC_ACUBE_ALLOW_PRODUCTION` **unset**. Check them with a test workspace against the sandbox.
7. Only then a pilot customer, §3.

| Rollback, when | Do |
|---|---|
| before any document was sent | disable the module for the tenant; restore code and database from step 2 if needed |
| after a document was sent | **never restore the database over it.** Turn the company's e-invoicing switch off: nothing new is sent or booked, sent documents keep being followed. Fix forward |
| A-Cube or the login is compromised | unset `NC_ACUBE_ALLOW_PRODUCTION` and restart the runner and web workers: the production host is unreachable from that moment |
