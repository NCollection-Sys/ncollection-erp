# UAE e-invoicing: demonstration guide (Sandbox)

For the owners of Balance Cloud and Atlas Core and the customers they invite. Arabic: `UAE_EINVOICING_DEMO_GUIDE_AR.md`.
No technical help is needed.

> **Sandbox Mode. Test documents only. No official fiscal reporting.** The invoices really travel from our ERP to A-Cube's
> test system and, through its test network, to the second test company. The tax authority's answers are **simulated by
> A-Cube**. They are never a government acceptance.

## Before you start

1. Open the workspace address you were given and sign in with the demo login you received separately.
2. Open **Accounting > UAE E-Invoicing**. A yellow line must say **Sandbox Mode**. If it says anything else, stop and tell us.
3. Open **Configuration > Service Providers**, the A-Cube line, and press **Check connection**. The screen shows whether the
   login works, the transport method (*Regular checks*), the last successful status read and the open alerts. No password
   or key is ever shown.

## The way of every invoice

**Customers > Invoices** > open the sample > **Confirm** > button **E-invoice** (top right) > **Prepare** > **Generate XML** >
**Validate** > **Submit to ASP**. Wait a minute, then press **Refresh status** (it also happens by itself).

You should see: accepted by the service provider, delivered to the buyer's side, and later the simulated answer of the tax
authority. The XML and, once it exists, the tax data document can be downloaded there; the **History** tab shows who did
what and when.

## The ten scenarios

| # | What to do | What must happen |
|---|---|---|
| 1 | Sample **DEMO-01**, one desk at AED 1,000 | 1,000 + 50 VAT = **1,050**, the same in the ERP, the XML and A-Cube |
| 2 | Sample **DEMO-02**: ten chairs with 10% discount, freight 50, loyalty discount 20 | 900 + 50 - 20 = **930**, VAT 46.50, total **976.50**. Freight and discount are shown as document charge and document allowance, set by themselves |
| 3 | Sample **DEMO-03**, zero-rated goods | 500, VAT 0. Category Z in the XML |
| 4 | Open DEMO-01 after it was accepted > **Credit Note** > confirm > e-invoice as above | A credit note that names the invoice it corrects |
| 5 | Sample **DEMO-05**, USD 1,000 | USD 1,050 on the invoice, and the VAT also in AED at the rate of the invoice |
| 6 | In the other workspace, send an invoice to this company. Here: **UAE E-Invoicing > Received e-invoices** | It arrives within the checking interval as a **draft** vendor bill, never posted. Checking again does not make a second bill |
| 7 | Sample **DEMO-07**: goods without a customs code (HS). Prepare it | It stops before sending and says what is missing. Open the product, enter HS code `88098432324`, press **Prepare again**, go on |
| 8 | Press **Submit to ASP** twice, or open the same invoice in two windows and submit in both | One document at A-Cube. The second attempt is refused |
| 9 | Prepared with us: we stop the connection of the workspace for some minutes | The invoice waits, an alert appears under **Monitoring**, and it is sent once by itself when the connection returns |
| 10 | **Monitoring** | Counters, open alerts, what to do, last successful read. An answer of the tax authority that is late is shown as late, never as accepted or refused |

In scenario 7 the correction happens before sending. An invoice that A-Cube itself refuses gets the button
**Correct and resubmit**, which makes a new version and keeps the refused one in the history.

An invoice with freight or a discount of the whole document (such as DEMO-02) is received by the other company as **Needs review**
with its figures, not as a draft bill: who bears freight in the accounts is that company's decision. Use DEMO-01 for scenario 6.

## VAT numbers

The provider does not say whether a VAT number belongs to the buyer; in our sandbox test another valid number was accepted.
Open the customer: next to the TRN you see its format and its **ownership**. Look the number up on the tax authority's
site (tax.gov.ae), then press **Record a check**. Only that source can make it *Ownership verified*, and a new number or a new
name must be checked again.

## Limits of this demonstration

* Nothing here is a tax document. Do not enter real customers or real tax numbers.
* The sandbox shows the way of a document. It does not prove that a company is registered or approved for production.
* A-Cube may change or reset its test system. Costs and conditions: `UAE_EINVOICING_COMMERCIAL.md`.
