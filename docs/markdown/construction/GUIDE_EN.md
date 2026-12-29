# Construction: guide

## Set up (Construction Administrator and accountant)

1. **People.** Settings > Users: give each person one Construction role (`ROLES.md`). Paying also needs the Invoicing role.
2. **Accounting policy.** The Project Accountant opens *Construction > Configuration > Accounting Policy*, chooses the accounts and
   the way revenue is recognised, and presses *Send for review*. Another person with the Approver role approves it. Invoices,
   custodies and expenses stay closed until then. A change is a new policy with a later date.
3. **Approval steps.** *Configuration > Approval Steps* holds who signs what, in which order and from which amount. A company or
   one project may have its own set, which replaces the default set.
4. **Controls.** *Configuration > Controls*: separate duties, and how much accepted work may exceed the BOQ quantity.
5. **Old projects.** *Configuration > Import*, in this order: projects, contracts, BOQ and its materials, subcontracts,
   certified quantities, custodies, expenses, payment requests. Download the template, fill it, upload, match the columns, *Check*, then *Import*. *Check* writes nothing. One
   wrong row stops the whole file and is named. Imported balances are marked as opening and post no entry.
   Certified quantities and custodies then wait for the normal approval, because later work draws on them. The file of certified
   quantities may carry *Retention still held* and *Advance still to recover* on the first row of a contract.

## A project from start to end

| Step | Where | Who |
|---|---|---|
| Open the project, add its team, *Start work* | Projects | Construction Manager |
| Owner contract, then its BOQ | Contracts > Owner Contracts > *BOQ* | Surveyor prepares; Project Manager and Approver approve |
| Resources of each work item; the budget: *Fill from the estimate* | BOQ line; Contracts > Budgets | Surveyor; Cost Controller |
| Material request: *Fill from the plan*, approve, *Create RFQs* | Materials > Material Requests | Procurement |
| Move to site, record what was used, wasted or returned | Materials > Material Movements | Storekeeper |
| Inspection request and decision; a rejection opens a non-conformance | Quality | Site Engineer; Quality Engineer |
| Measured work; the Project Manager accepts the quantity | Execution > Site Measurements | Site Engineer |
| Advance and progress certificates: *Bring in accepted work* | Execution > Owner Certificates, Subcontract Certificates | Surveyor; two approvals |
| *Create invoice* on an approved certificate, check it, confirm it | the certificate | Accountant |
| Variation: quantities, prices and days | Contracts > Variations | Surveyor; two approvals |
| Custody: *Pay out*, expenses against it, *Return the rest* | Finance | Engineer asks; Accountant pays |
| Payment request: four signatures, then *Pay* | Finance > Payment Requests | Engineer; Accountant pays |
| Site updates: status, progress, notes and photos | Execution > Site Updates | Site Engineer |
| Bank guarantees and insurance; the responsible person is reminded before the end | Contracts > Guarantees and Insurance | Surveyor or Accountant |
| Retention release certificate, *Check before closing*, *Close* | contract, project | Manager |

## Worth knowing

- **Measured, accepted, certified** are three quantities. Only accepted work can be certified, once, up to the contract quantity.
- **Correcting.** Draft and rejected documents can be changed. An approved one is corrected by *Reverse* (certificate, measurement),
  *New version* (budget, inspection plan) or a variation (contract). An invoiced certificate is reversed with a credit note.
- **Cost** is what is posted on the project's cost centre. Material becomes a cost when it is used on site, not when bought.
- **Committed** is what orders and subcontracts still have to cost, and material on site that nobody used or returned yet.
- **View** shows the very PDF that *Print* gives. *Excel* gives the same document as a sheet.
- **Reports** show only what the role may see. The filters apply to the PDF and the Excel file too.
- **Without Purchase or Inventory** requests are still approved and followed, and no order or stock move is made.

## New in 19.0.1.2.0

- **Dashboard:** the first page: figures of owner contracts and subcontracts, contracts in progress, what waits, what is late.
- **Measurement:** enter a quantity or a percentage; the other is worked out, with previous, to date and remaining. *Bring in the BOQ
  items* fills the sheet.
- **From measurement to certificate:** *Certificate of the accepted work* on an approved measurement.
- **One invoice for several certificates:** select certificates of one contract in the list, then *One invoice for the selected*.
- **Correction:** tick *Correction*, write why, and enter what is taken back as a negative quantity.
- **Work completed:** stops measuring, varying and certifying; retention and collection go on. A manager may reopen the contract.
- **Advances and retention:** a page of the contract with what is recovered and left of each advance.
- **Access:** who sees the contract inside the company, who sees it on the portal, and whether amounts are shown there.
- **Portal:** the other party follows the contract, prints its documents, and sends measurements and variation requests for review.
