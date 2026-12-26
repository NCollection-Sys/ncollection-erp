# UAE e-invoicing with several service providers

One company sends through ONE accredited service provider (ASP) at a time, and may change it. Different companies, in
one database or in different ones, may use different providers at the same time. This page says how the engine keeps
documents, credentials and history apart, how a change of provider runs, and what each provider is proven to support.

Arabic step-by-step guide for operators: `UAE_EINVOICING_PROVIDERS_GUIDE_AR.md`.

Code: `ncollection_uae_einvoicing` (`lib/routing_policy.py`, `models/connection.py`, `models/settle.py`,
`models/transport.py`), one optional module per provider.

## 1. The words

| Word | Record | Meaning |
|---|---|---|
| Connection | `ncollection.einvoice.provider` | one company + one provider + one environment + one account. Never reused for another account |
| Route | `ncollection.einvoice.route` | which connection of a company is in use, per kind of environment (sandbox / production), and its **generation** |
| Generation | a number that only grows | increases with every activation. A document remembers the one it was queued for |
| Route event | `ncollection.einvoice.route.event` | append-only history: who approved, activated, drained, archived, confirmed, and when |

A connection is `staged`, `approved`, `active`, `draining`, `retired`, `archived` or `quarantined`. Only `active` and
`draining` belong to the route; only `active` sends. PostgreSQL itself refuses a second one (a partial unique index).

## 2. The rules that cannot be bypassed

1. **A document belongs to the connection it was queued for.** Provider, environment, account, generation, idempotency
   key and the XML digest of a submission never change, for `sudo` either. Status reads, retries, events, webhooks and
   evidence go there and nowhere else.
2. **A document is sent only when its own connection is the one in use, in the same generation, for the same account,
   in the same database**, and when nothing is known to have left before (`authorize_send`). The answer is derived on the
   server, never from a request.
3. **The send holds the route.** The job holds `FOR SHARE` on the route until its transaction ends; a change takes
   `FOR UPDATE`. The intent to send is committed before the call, so a killed process leaves a trace.
4. **An unknown outcome is never resent blind.** The provider is asked. A document it holds is adopted. Its absence counts
   only for a provider that can prove it (`proof_of_absence`), after the grace period and after two negative answers at least
   five minutes apart. A provider without that capability leaves the document to a person ("Settle").
5. **One fiscal number of one taxpayer is submitted once**, whatever the connection (unique index over TIN,
   environment, document kind and number). A withdrawn or refused document frees it. A provider that says it holds another
   document under the number does not: that is an open outcome, settled by its written statement only.
6. **No fallback.** Nothing chooses another provider by itself, ever.
7. **Same id, other provider: another document.** Provider ids, events and inbound cursors are unique per connection.
8. **A received document is recognised across providers** by supplier, number and UUID. A true duplicate is linked; the
   same number with other content is held for review, and an e-invoicing manager decides ("Decide", with a reason): another
   document, or not valid. Nothing received is ever posted.
9. **A copy or a renamed database sends nothing** until an activation administrator confirms it.
10. **Used records and used adapters stay.** A connection that carried a document is archived, not deleted, and its adapter
    module cannot be uninstalled.

## 3. Changing the provider

Right: *E-Invoicing Activation Administrator* (implied by no role, so an Owner cannot give it to themselves).
E-Invoicing > Configuration > Service providers.

1. **Prepare** a new connection: provider, environment, account, credentials (write-only, encrypted).
2. **Check** it: the provider must confirm the login and that the account is this company's TIN. Nothing is sent. Another
   login, environment or TIN afterwards undoes the check and the approval.
3. **Approve** it. Production also needs the company's own appointment of that provider (reference, date, evidence file)
   and the explicit production confirmation. A partner account at a provider does not replace either.
4. **Drain** the one in use: new submissions are refused with a message, what is on its way finishes.
5. **Switch.** Refused while a document waits to be sent or its outcome is unknown. Documents not sent yet can be withdrawn
   (they are then submitted again by a user) and unknown ones settled with the provider's written statement.
6. The old connection is *retired*: it still reads the answers to its own documents. **Archive** it when none is awaited. A
   sandbox that production replaces is archived at once: test documents never reach the books of a live company.

Going back is the same procedure in the other direction: a new, audited activation with a new generation. Nothing is undone.

A connection that was set aside (*quarantined*) holds the change too, until its open documents are settled.

Credentials may be rotated at any time while they open the same account. Another login name or account is another connection.

**Credit notes for an old invoice** go through the connection in use and refer to the original by number and date. When the
original was reported through another connection, the document waits until an e-invoicing manager confirms that the
provider in use can take a reference to it; the confirmation ends with the next change of provider. When this system holds
no e-invoice of the original at all, the check of the document says so, and the user decides.

**A document the provider took and later calls refused** in words its documentation leaves open changes no state by itself.
An activation administrator records the provider's written statement: *delivered* closes the question, *refused* lets the
invoice be corrected.

## 4. What each provider is known to support

An adapter names its `CAPABILITIES`; what is not named is refused before anything is queued, or shown as not available.

| Capability | A-Cube | DocFlow |
|---|---|---|
| Invoice, credit note, self-billed | yes (sandbox, 2026-12-22) | documented, never tried |
| Proof that a document did not arrive | yes | **no**: nothing says the list is complete |
| Received e-invoices | yes | **no**: not documented as a complete list |
| Message level status | yes | **no**: the meaning of its statuses is not documented |
| Tax authority evidence | yes | **no**: not documented |
| Callbacks | a trigger only (unsigned) | signed (HMAC-SHA256), used as a trigger only; off by default |

"yes" for A-Cube describes its sandbox. Production is not approved for any provider.

### DocFlow

Module `ncollection_uae_einvoicing_docflow`, built from <https://www.docflow.ae/api> and
<https://www.docflow.ae/webhooks-api> as read on 2026-12-25. **No DocFlow account exists yet; it was never run against a
DocFlow server.** Before a sandbox trial DocFlow must provide a sandbox login and the company's ID, and answer in writing:

1. What does `POST /api/v1/invoices/ubl?submit=true` return, for success and for refusal? Is there an id in it?
2. Is a second submission of the same document or number refused? Is there an idempotency key?
3. Is `GET /api/v1/invoices` complete and current right after a submission, so that absence proves absence?
4. Who decided *Received*, *Accepted*, *Rejected*, *Paid* and *Revoked* on a sent invoice?
5. How are received invoices listed completely, and their original XML read?
6. How is the result of the tax data report to the FTA read, and its evidence?
7. Request limits, token lifetime, and whether an ordinary user may read its own company (the reference says "Partner JWT").

Until question 3 is answered a lost answer waits for a person; until 5 and 6 are answered a company that must receive through
its provider, or show the authority's answer, cannot rely on this adapter. Server switch for production:
`NC_DOCFLOW_ALLOW_PRODUCTION=1` (not set anywhere).

### A new provider

A module of its own with one adapter class (`lib/adapter_contract.py`), its fields on the connection, `_nc_environment`,
`_nc_identity`, `_nc_account_key`, and the contract suite (`tests/adapter_contract.py`). The engine does not change:
`tests/test_connection.py` proves it with two adapters that exist only in the tests. Add the module to `gated_modules.py`.

## 5. Upgrading from the one-provider version

`migrations/19.0.2.0.0` runs without any network call and may run again without effect. A provider record becomes the
connection in use when its documents all went through the environment and company it names now, and it was confirmed or used
before. One that was only prepared stays *staged*. Anything doubtful is **quarantined**: it sends nothing, its documents and
their history stay, its fiscal numbers stay taken, and an administrator decides. Nothing that did not send before starts
sending. A production connection must be confirmed again, because the company's appointment of the provider is now required
on record.

Back to the earlier version: restore the backup taken before the upgrade. The earlier code cannot run on the upgraded
database (it expects one provider record per company).

## 6. Watching it

E-Invoicing > Monitoring raises, per connection: route missing or doubtful, a change left unfinished (draining), access to an
old provider lost while answers are awaited, no provider that delivers received e-invoices, quarantined records, unknown outcomes, late answers, and "the provider reported
something that needs a decision". What a provider cannot tell is said on the document, not counted as late.

## 7. Proving it

* `tests/test_routing_policy.py`, `tests/test_connection.py`: the rules above, on one database connection.
* `scripts/dev/einvoice_routing_concurrency.py`: real PostgreSQL concurrency on a throwaway database: six workers on one
  document, six documents at once, the process killed after the provider accepted, two activations at once, a change of
  provider during a send. The stand-in providers keep everything they receive, so a second send would be seen.
* `scripts/dev/docflow_sandbox_check.py`: opt-in, read only, against the real DocFlow sandbox once a login exists.
* The provider modules' tests run against scripted servers. They prove that we speak the documented interface, not that a
  provider behaves that way.
