# Construction: decisions

**D1. One module.** The master instruction asks for one addon and one entitlement. Purchase, Inventory, Sales, CRM, Timesheets
and Payroll are therefore reached through registry checks and not through bridge modules.

**D2. No OCA adoption.** Reviewed as candidates, by source and manifest only (they were not run):

| Candidate | Result | Reason |
|---|---|---|
| `purchase_request` | not adopted | keeps no work item through a merge of two requests for the same product |
| `base_tier_validation` | not adopted | a second approval engine beside the document workflow; per-project steps and separation of duties are needed |
| `hr_expense_advance_clearing` | not adopted | the holder is an employee only; a site custody may belong to any contact |
| `quality_control_oca` | not adopted | no inspection plan versions, no non-conformance, no gate on certified quantity |
| `contract` | not adopted | recurring billing, not measured work |
| Marketplace construction apps (SDLC, CONSTRA, Grev, Bithost) | excluded | OPL-1: LICENSE RESTRICTED; no code, text or layout was taken |

**D3. Work item identity.** A BOQ line is a version; the *work item* behind it is permanent. Measurements, certificates,
subcontract shares, materials, costs and inspections point at the item, so a new BOQ revision never cuts the history.

**D4. Prices of certified work.** A certificate line keeps the price it was approved with. A variation or a new price applies to
quantities certified later. A retroactive price is its own approved variation.

**D5. Three quantities.** Measured, accepted and certified are separate. Certifiable = accepted less already certified, and never
above the contract quantity as varied. Owner and subcontract sides are counted apart.

**D6. A certificate posts nothing by itself.** Approval is operational. The accountant creates a draft invoice or bill from it,
once per document, purpose and version. Reversal is a linked negative certificate and a credit note.

**D7. Accounting policy per company and date.** Accounts, recognition method and the tax treatment of advances are data that an
accountant prepares and somebody else approves. Without an approved policy nothing sensitive is posted.
*Needs approval by the owner's accountant for each company and country. The software makes no IFRS 15, tax or legal compliance
claim.*

**D8. Cost is counted once.** Actual cost is read from posted analytic lines on expense accounts. A purchase for stock is not a
cost until its material is used. Timesheet hours are shown as an estimate beside the actual cost and never added to it. An
allocation moves cost between projects inside one account.

**D9. Committed cost** is what approved subcontracts and confirmed purchase orders still have to cost. Material received and not
used stays in this figure, also on a finished project, until it is used, returned or written off.

**D10. Locks.** A balance is protected by an UPDATE on its owner row, in id order, so that PostgreSQL makes the second transaction
fail to serialise and Odoo runs it again on the new balance. Proven with `evidence/race.mjs`.

**D11. Printing** uses the existing document engine: View and Print are the same file, with the company's layout, stamp and
signature boxes.

**D13. The books and the documents tell one story.** The invoice of a certificate and the bill of an expense carry a signature of what
the document said: accounts, taxes, cost centres, party, amounts. Posting refuses an invoice that was changed by hand. An entry a
construction document posted (expense, allocation, recognition) is undone from that document only; so is every credit note.

**D14. A reversal is a mirror.** Same lines, accounts, taxes and rate as the original, whatever the policy says later. Nobody edits
it. An advance that was recovered, or retention that was released, is unwound from the last document backwards.

**D15. Tax of an advance.** When the policy taxes the advance invoice, its recovery carries the same tax with the opposite sign, so
the tax of the whole contract is charged once. Whether an advance is taxed at all is the accountant's choice in the policy.

A retention release carries no tax: the full tax was due with the work (open question 2 asks an adviser to confirm it).

**D16. Balances move from where they sit.** Retention, advances and custodies leave the account they were posted to, also after a new
policy named another one.

**D17. Revenue over time: limits.** Earned value is measured without tax, at the price of the day the work was accepted, and less
what an invoice already put into revenue and what was in the books before this system. Two cases are refused instead of guessed: a
contract in a foreign currency, and cost to cost with several owner contracts on one project. Commitments are always as of today:
Odoo keeps no history of what an order still had to deliver on an earlier day.

**D18. Rounding.** A certified amount is the value to date less the value before, so the last certificate ends on the contract's own
amount. Rates keep the decimals of *Product Price*.

**D19. Opening balances.** Opening quantities, retention, advances and custodies wait for the normal approval steps while *Separate
construction duties* is on. Paid requests and expenses already in the books are recorded as facts: no balance rests on them.
Revenue already in the books is one figure for the contract, settled by its first recognition. When part of an advance is brought
in, the whole advance counts as paid out before.

**D20. Credit notes.** A credit note made by hand and matched with a certificate's invoice is not a payment. It is named among the
open points, and the contract does not close until a certificate says the same.

**D12. Reference sites.** Only the public pages were read. They describe features and show no screens or rules, so equality with
that product is NOT YET VERIFIED and is not claimed.

**D21. Second round, version 19.0.1.2.0.** The functions of a public marketplace page for construction contracts were compared with
this module, and the missing ones were built here. Its code, texts and images were not used.

**D22. Corrections.** Accepted or certified work is taken back on a document marked as a correction, with a reason on it, never by a
silent negative line. A measurement never goes below what is certified, and a certificate gives back at the price it was certified at.
A certificate that ends below zero becomes a credit note.

**D23. End of the work.** Approving the final account, or *Work completed*, moves a contract to *Completed*: nothing more is measured,
varied or certified, while retention, invoices and payments go on. A manager may reopen it. *Closed* still needs every balance at zero.

**D24. One invoice for several certificates.** Only certificates of one contract, not yet invoiced, and only when the invoice total
equals their sum; a tax rounding difference refuses it instead of hiding it. Paid and due are shared by the net amount of each one.

**D25. Portal.** A person sees a contract only when it names them, through controllers that check it on every request: portal users get
no right on any Construction model. A subcontractor sees their own quantities, never the owner contract they were measured on. What they
send waits for the normal review. *Show amounts* off removes money from the pages and from the PDFs.

**D26. Named users.** A contract may name the only people who see it. The project manager and *All projects* still do. The totals of a
project keep counting it.

**D27. Advances.** The recovery by advance is read, oldest first, from the approved certificates. It is a view, not a new posting.

**D28. Guarantees and insurance** (2026-12-29, following Odoo's Fleet contracts). A register, not accounting: type, given or received,
bank or insurer, amount, dates, responsible. It expires by date; one activity reminds the responsible person before the end. A running
guarantee does not block closing a contract: a maintenance guarantee outlives it. Nothing is posted.

**D29. Site updates.** The site diary is Odoo's own project updates, opened on construction projects. They start empty, without Odoo's
summary of the project's profitability. A site engineer writes their own; the project manager edits all.

**D30. What stays as it is.** Retention is released by an invoice, not a journal entry: money due is an invoice in Odoo. A delay penalty is
a certificate deduction (*Penalty*). Price escalation is a variation order. A tender is an opportunity or quotation, or a purchase
agreement, linked by the contract's origin.

## Open, for a person

1. Accounting policy accounts and recognition method per company (accountant).
2. Tax on advances and retention, withholding and stamp duties per country (accountant or tax adviser). Today the full tax of the
   work is due with its certificate, and a retention release carries none; if a country taxes retention on release, that is a new rule.
3. Commercial: price, plans, trial (owner).
4. Business acceptance of each row of `matrix.csv` (owner).
