# UAE e-invoicing: what A-Cube and the UAE rules say about cost and terms

Read on **2026-12-23** from the pages named here. "Not stated" means that no page we read says it; nothing was filled in.
No subscription was bought, no agreement accepted, no paid service activated.

## The two answers that matter

1. **Testing is free.** A-Cube offers its sandbox free of charge and without an obligation to buy ([S1], [S2]).
2. **Production is not simply free, but a yearly free amount is laid down by UAE regulation.** An accredited provider must
   declare that it gives **each End User 100 free e-invoice exchange and reporting services a year, counted from the
   signature of that End User's agreement** (Ministerial Decision 168 of 2026, Article 9(4) with Article 4(1)(g), [R1]).
   A-Cube is on the Ministry's list of accredited providers, number 188961 ([R2]).

What follows from the wording of [R1], and must still be confirmed by A-Cube in writing:

* An *End User* is the entity responsible for the content of the documents it exchanges (Article 1): a customer company, not
  our platform. So the 100 are **per company**, not 100 for all of Balance Cloud or Atlas Core.
* They run from the signature of an agreement: **an agreement is needed also for the free ones**.
* Whether one invoice uses one service or two (exchange, and reporting), and whether received e-invoices count, is not
  stated. Plan with the worse case, 50 invoices a year, until A-Cube answers.

## Sandbox

| Question | Answer | State | Source |
|---|---|---|---|
| Free? | Yes, no obligation to buy | Confirmed | [S1], [S2] |
| Does it expire? | Not stated | Ask | |
| Limit on transactions? | Not stated | Ask | |
| Credit card or contract? | Only a registration by e-mail is described | Implied | [S1] |
| Several test companies? | Yes: the quick start itself uses two. No maximum is stated | Confirmed / ask | [S3] |
| Customer demonstrations? | Not stated. The only stated limit: test companies and test documents only | Ask | [S4] |
| Demonstration in our hosted ERP? | Not stated | Ask | |
| One account for both platforms? | Not stated. Technically it works: one account holds several companies | Ask | |
| Separate credentials per company? | Not described; an account has its login, companies are assigned to it by TIN | Implied | [S3] |
| Did our tests cost anything? | A-Cube's usage report for our sandbox account shows no counted or charged operation for November and December 2026 | Observed 2026-12-23 | [S5] |

The tax authority's side of the sandbox is a simulation ([S4]): a sandbox answer is never a government acceptance.

## Production

| Question | Answer | State | Source |
|---|---|---|---|
| Free tier of A-Cube? | None is published by A-Cube | Not stated | |
| Free yearly amount? | 100 services per End User by regulation | Confirmed in the regulation; how A-Cube applies it: ask | [R1] |
| Subscription mandatory? | Not stated on the pages that exist today. An older A-Cube page about a yearly subscription is gone (404) | Ask | |
| What is charged? | A-Cube's usage report counts operations and their cost in EUR without VAT, **per company**, sent and received separately. The example prices in it are about Italy | Counting confirmed; UAE prices: ask | [S5] |
| Received documents charged? | They are counted separately in the report; a UAE price is not stated | Ask | [S5] |
| API calls charged? | Not among the operation types shown | Ask | [S5] |
| Setup fee, minimum commitment? | Not stated | Ask | |
| Partner agreement? | Three levels, Standard, Premium and Gold; the page is about resellers and software houses, with a margin that grows with volume | Confirmed; conditions: ask | [S6] |
| Several customers under one agreement? | Not stated. Each company is onboarded by itself in any case | Ask | [S6], [S7] |
| Rate limit? | Not stated. A `429` answer is respected by our software | Ask | |
| Support, SLA? | Mentioned, without figures | Ask | [S6], [S8] |
| Does it check who owns a VAT number? | Of **its own customer**: the identity is verified through EmaraTax at onboarding. Of the **buyer** on an invoice: not stated, and our sandbox test showed it does not | Confirmed / observed | [S7] |

## Steps before a company may send for real

1. The company is subject to UAE e-invoicing and has a TIN; one tax adviser confirms the treatment of its invoices.
2. An agreement with an accredited provider (the FTA asks for a commercial arrangement, [R3]).
3. The TIN is reserved for A-Cube (held for 7 days); the taxpayer signs in to **EmaraTax**, chooses A-Cube, and confirms ([S7]).
4. A-Cube registers the company on Peppol. A-Cube states that a sandbox account which becomes a customer gets production
   without a further action ([S9]): **from that moment only our own switches keep production closed.** They are the server
   switch, the provider's environment, and the confirmation by an activation administrator (`UAE_EINVOICING.md`).

## Letter to A-Cube (sales-ae@a-cube.io, the address on the Ministry's list): not sent

1. How do you apply the 100 free services of Article 9(4) of Decision 168? Per TIN? Does one invoice use one or two? Do
   received documents, credit notes and refused documents count?
2. UAE prices: per document sent, received, per company, setup, minimum, contract period, unused volume?
3. One partner agreement for our two ERP platforms and all their customers? Who signs for each End User, and who is billed?
4. May we demonstrate the sandbox to customers inside our hosted ERP? Limits, expiry, number of test companies?
5. Rate limits in sandbox and production? Support hours and SLA figures?
6. Do you verify the buyer's TRN, or offer a service for it?
7. After how long without an answer of the tax authority should we contact you?
8. Can webhooks be signed, and limited to one company? Can the webhook's token be hidden from other administrators?
9. What exactly enables production on our account, and can it stay disabled until we ask?

## Sources

* [R1] [Ministerial Decision No. 168 of 2026](https://mof.gov.ae/wp-content/uploads/2026/10/Ministerial-Decision-No-168-of-2026-on-Eligibility-criteria-and-Accreditation-Procedure-EN-FINAL.pdf), Ministry of Finance (in force since 2026-10-01)
* [R2] [Accredited service providers](https://mof.gov.ae/en/about-us/initiatives/einvoicing/einvoicing-accredited-service-providers-asps/), Ministry of Finance, row 62
* [R3] [UAE eInvoicing](https://tax.gov.ae/en/content/uae.einvoicing.aspx), Federal Tax Authority
* [S1] [Free sandbox environment](https://acubeapi.com/en/services/free-sandbox-environment) · [S2] [UAE introduction](https://docs.acubeapi.com/documentation/gov-ae/) · [S3] [Quick start](https://docs.acubeapi.com/documentation/gov-ae/quick-start)
* [S4] [Sandbox](https://docs.acubeapi.com/documentation/gov-ae/environments/sandbox) · [S5] [Usage statistics](https://docs.acubeapi.com/documentation/common/usage-stats) · [S6] [Partners](https://www.acubeapi.com/en/partners)
* [S7] [Onboarding](https://docs.acubeapi.com/documentation/gov-ae/legal-entities/onboarding) · [S8] [UAE product page](https://www.acubeapi.com/en/uae/api-e-invoicing-uae) · [S9] [Production](https://docs.acubeapi.com/documentation/gov-ae/environments/production)
