# Customer / Supplier account status and the Balance button (Requirement 05)

Source: `ncollection_account_reports/models/res_partner_financial.py` and `document_balance.py`.

## Status (Customers / Suppliers lists)

Decided from posted receivable (customers) or payable (suppliers) items of the current company, never from the sign
alone. Balance and overdue amounts are taken on the partner's side (positive = owed by the customer / owed to the
supplier).

| Order | Status | Rule |
|---|---|---|
| 1 | No Activity | no posted item on the account at all (a new partner is never "Fully Paid") |
| 2 | **Fully Paid** | items exist and the balance is zero (currency rounding) |
| 3 | **Over Paid** | the balance is reversed: overpayment, unapplied payment or credit note |
| 4 | **Over Due** | an amount is owed AND an open item (unreconciled, residual still owed) is past its due date — also when partly paid |
| 5 | Partially Paid | owed, nothing past due, an open invoice / bill is partly paid |
| 6 | Not Yet Due | owed, nothing past due |

Business rules: overdue dominates partly paid (the overdue remainder is the actionable fact). Multiple invoices: one
overdue item is enough. Unallocated payments reduce the balance (a fully covered partner is Fully Paid or Over Paid
even if the payment is not matched yet). Arabic: مدفوع بالكامل، مدفوع بالزيادة، متأخر السداد، مدفوع جزئياً، غير مستحق بعد.

## Balance button

On invoices, bills, credit notes, receipts and payments: `Balance <amount> <currency>` = the Partner Summary's closing
balance (posted items, current document company, company currency, debit − credit: a customer who owes is positive, a
supplier we owe is negative). Never a document's residual, a draft or pending payment, or a document currency. Not
stored: recomputed on every read. The button still opens the Summary.

Known limit: a posted item dated in the future is counted by the list and the button but not by a Summary run up to
today.
