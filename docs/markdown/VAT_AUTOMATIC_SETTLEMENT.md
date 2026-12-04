# Automatic VAT settlement (R10): accounting rules and the per-company activation plan

Code: `custom_addons/ncollection_account_core/models/vat_settlement.py`. Tests: `tests/test_vat_settlement.py`.

## 1. What it does

The feature is opt-in **per tax group, per company**.

When a document with VAT of an enabled group is posted, one settlement entry, dated with the **document's own accounting date**, does two things:

- It moves that VAT out of Input VAT or Output VAT.
- It puts the group's net position on the right side:
  - **VAT Receivable** when recoverable input VAT exceeds output VAT.
  - **VAT Payable** when the business owes VAT.
  - Never both at once.

The settlement entry carries no tax line, tax tag or tax grid. The VAT return still reads the source documents, so nothing is declared twice.

## 2. Historical accuracy (fixed in the R10 review)

Before the fix, a backdated document was split using the position **as of today**. Example:

- A bill dated 5 March is posted after April's sales already exist.
- Its settlement, dated 5 March, was based on April's position.
- The Balance Sheet as of March then showed the wrong side: payable instead of receivable.

Now:

1. The split of a settlement dated D uses the position **as of D**: settlement entries dated on or before D.
2. A posting dated D shifts the net of every later date. So the engine walks the later settlement dates in order, and on each date where the split would be wrong it adds one split correction **dated that day**.
   - A correction is net zero: it only moves money between payable and receivable.
   - Between two settlement dates the two accounts do not move.
   - So the split is right on **every** date.
   - A document posted today has no later dates and adds nothing.
3. Reopening a document reverses its settlement on the settlement's own date and re-applies the same walk.

Proof:
- `test_backdated_bill_keeps_every_historical_balance_sheet_right` checks payable and receivable on seven dates, before and after the reopen and repost.
- `test_backdated_sale_flips_a_later_receivable_day`.
- `test_each_period_settles_exactly_the_tax_return_figures`: per month, what the settlements move equals the tax lines the return reads.

## 3. Lock dates

- A document is booked by Odoo after the lock date, and its settlement uses the document's own date. So nothing is ever settled into a locked period.
- Later corrections are dated after the document, so they are never inside the lock either.
- Reopening a document in a locked period is refused by Odoo. Its settlement stays exactly as it was: the refusal rolls back the reversal too.
- Tested in `test_lock_date_is_respected_and_never_settled_into`.

## 4. Concurrency

Postings on one group are serialised by two mechanisms:

- A transaction-scoped advisory lock.
- A row touch on the tax group. Under Odoo's REPEATABLE READ, the second poster gets a serialization failure and is retried by Odoo's request retry, reading the fresh position.

Exactly-once per document and group comes from the check under the lock.

Evidence: `C:\nc-work\nine\vat_concurrency.py` posts four documents of one group at the same instant from four real connections, on a scratch copy. Its output is in the release evidence.

## 5. Never retrospective

- Nothing dated before the group's **Settle From** date is ever settled. History stays where it was, and no catch-up entry is ever posted.
- Activating the feature posts nothing by itself.
- The start date and accounts are frozen once a settlement exists. To change them, switch the feature off and on with a new start date.

## 6. Activation plan, per company (do not activate globally)

Do this for each company, by its accountant, on a business day, **after** this release is deployed:

1. **Choose the start date**: the first day of the next VAT period that is not yet filed. Example: 1 January for a quarterly filer whose Q4 return is not yet filed.
   - Never a date inside a filed period.
   - Never a date before the company's lock date.
2. **Check the accounts** on the tax group:
   - VAT Payable must be a liability.
   - VAT Receivable must be an asset.
   - Both must be balance-sheet accounts. This is enforced, and on UAE / Egyptian charts it is Odoo's own pair.
   - Check them with the Chart of Accounts.
3. **Choose the settlement journal**: a Miscellaneous journal.
4. **Record the before figures**: run the Balance Sheet and the Trial Balance as of the day before the start date, and keep them.
5. **Enable** Automatic VAT Settlement on the tax group (Accounting > Configuration > Taxes > Advanced Options) with the start date.
6. **Verify**:
   - Post the first document on or after the start date.
   - Click the VAT Payable / Receivable amount on the Balance Sheet. The detail must reconcile: opening + movements = closing.
   - The Trial Balance before the start date must be unchanged.
7. **Back out if needed**: as long as no document has been posted after the start date, switch the feature off. Afterwards, switch it off, and existing settlements stay as audited history.

Companies on production are **not** activated by the release. Activation is a separate, per-company decision recorded in the release report.
