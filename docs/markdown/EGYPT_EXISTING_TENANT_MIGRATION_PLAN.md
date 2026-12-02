# Egypt localization of the two existing tenants WITH posted entries — migration plan

Status: **PROPOSAL — nothing has been changed.** Each tenant needs its own written approval (section 6) before any step
runs. Release `a7e9d74d` already localized the Egyptian tenants with empty books (BC `fresh`, Atlas `ahmed`, `andalus`,
`fresh`; Atlas `sys` was provisioned correct). Facts below were read on 2026-12-03, read-only.

## 1. Why these two cannot be localized in place

Odoo Community cannot replace a company's chart of accounts or change its base currency while posted journal items
exist (it refuses the currency change; loading a second chart over the first leaves two overlapping charts). Our own
`apply_localization.py` therefore refuses both databases. A correct result needs the books re-based on the Egyptian
chart (`l10n_eg`, chart `eg`, EGP, 14 % VAT). Every option below keeps a full, restorable copy of the current books.

## 2. Facts

| | Balance Cloud `andalus` | Atlas Core `hasan` |
|---|---|---|
| Company | Andalus | Hasan Microwave |
| Base currency / chart | EGP / generic | **USD** / generic |
| Posted documents | 6 customer invoices, 2 vendor bills, 1 purchase receipt, 5 entries | 1 customer invoice, 2 vendor bills, 9 entries |
| Draft documents | 2 customer invoices | 1 purchase receipt |
| Period | 2026-10-27 to 2026-11-22 | 2026-12-01 to 2026-12-02 |
| Currencies on lines | EGP only | USD 23 lines, EGP 2 lines |
| Payments | 6 (5 paid, 1 in process) | 12 (6 paid, 3 in process, 3 draft) |
| Reconciliations | 7 partial, 2 full | 3 partial |
| Taxes used | generic "15%" (2 tax lines) | none |
| Open receivable / payable | 893.50 / 5,057.50 | −1,600.00 (credit) / 3,260.00 |
| Non-zero accounts | 9 (incl. COGS 10,000.00, Outstanding Payments −5,000.00) | 9 (incl. Bank Suspense 600.00, Expenses 3,400.00) |
| Stock / sale / purchase orders | none | none |
| Attachments on documents | none | none |
| Lock dates | none | none |

Observations to confirm with each customer: `andalus` charged **15 %** VAT (Egypt's standard rate is 14 %) and carries
COGS 10,000 against sales 1,097; `hasan` has two days of entries, a credit balance on receivables and 600 in the Bank
Suspense account. These look like set-up or trial data — if so, Option C below is the simplest correct route.

## 3. Options

| | A. In place | B. Opening balances on a fresh Egyptian chart | C. Re-key on a fresh Egyptian chart |
|---|---|---|---|
| What happens | load `eg` over the existing books | archive current books, clear accounting, load `eg`, post ONE opening entry per account + open invoices/bills as opening items | archive current books, clear accounting, load `eg`, re-enter the documents themselves |
| Detail kept in the live books | everything | balances + open items only; history in the archive | every document, re-created under Egyptian accounts and taxes |
| Feasible | **No** (refused by Odoo; currency cannot change) | Yes | Yes (volumes are small) |
| Amounts change | — | no (balances carried at their current value; hasan converted USD→EGP at an agreed rate) | only where the tax rate is corrected (15 %→14 %) or currency converted |
| Effort | — | about 1 hour per tenant | about 2–3 hours per tenant |
| Best when | — | the history matters but must not be re-keyed | the data is set-up / trial data, or the customer wants Egyptian tax on every document |

"Clear accounting" means: posted documents are reset to draft and deleted, payments cancelled and deleted,
reconciliations removed — only inside the tenant's own database, only after the archive (section 4) is verified.
Contacts, products, users, CRM, attachments, the audit log and everything outside accounting are untouched.

## 4. Safeguards (both tenants, every option)

1. Full backup: database dump + filestore, checksummed, restore tested on a scratch copy (same procedure as releases).
2. Read-only archive: a separate database `<tenant>_archive_20261203` restored from that backup, kept on the platform
   and reachable by the operator; plus a PDF and XLSX export of the General Ledger, Trial Balance, Partner Ledger,
   every invoice / bill and every payment, attached to the tenant record.
3. Rehearsal of the exact steps on a private copy (the private rehearsal database used for releases): the result is
   compared against the expected opening balances / re-keyed totals before anything touches production.
4. Maintenance window agreed with the customer (users signed out; the tenant shows the maintenance page).
5. After: Trial Balance of the new books = the approved opening figures (B) or the re-keyed totals (C); partner
   balances checked one by one; audit log keeps a record of every step; localization state recorded on the platform.
6. Rollback at any point before the customer resumes work: restore the backup (minutes).

## 5. Recommended plan

### Balance Cloud `andalus` — recommendation: **B** (opening balances), or **C** if the customer confirms trial data

1. Confirm with the customer: is the 15 % VAT on the 6 invoices correct for them, and is the data real?
2. Safeguards 1–4.
3. Clear the accounting (section 3), install `l10n_eg`, load chart `eg` (EGP stays EGP).
4. B: one opening entry dated 2026-11-30 (or the agreed cut-over date) with each non-zero balance mapped to its
   Egyptian account (mapping table produced in the rehearsal, e.g. 121000 → Egyptian receivables, 211000 → payables,
   cash/bank to the new bank and cash journals), plus the open customer invoices (893.50) and vendor bills
   (5,057.50) as opening items per partner so they can still be paid and matched. The in-process payment is re-created.
   C: re-enter the 14 documents and 6 payments with Egyptian accounts; taxes at the rate the customer confirms.
5. Safeguard 5; customer sign-off on the Trial Balance and partner balances.

### Atlas Core `hasan` — recommendation: **C** (re-key), because the base currency must change USD → EGP

1. Confirm with the customer: the books start 2026-12-01; which documents are real; the USD→EGP rate to use for the
   23 USD lines (or whether they were meant to be EGP from the start).
2. Safeguards 1–4.
3. Clear the accounting, install `l10n_eg`, load chart `eg` → company currency EGP.
4. Re-enter the 3 documents, 9 entries and the 6 paid / 3 in-process payments in EGP with Egyptian accounts; the 3
   draft payments and the draft receipt are re-created as drafts. Bank journals (two banks + main safe) are re-created
   with the same names.
5. Safeguard 5; customer sign-off.

Expected downtime: about 1 hour (`andalus`, B) and about 2 hours (`hasan`, C), mostly verification.

## 6. Approvals needed (per tenant, in writing)

- [ ] `andalus`: option chosen (B or C), cut-over date, VAT rate confirmation, maintenance window, and explicit approval
      to clear the accounting of the live database after the archive is verified.
- [ ] `hasan`: option C, USD→EGP rate (or "was always EGP"), maintenance window, and explicit approval to clear the
      accounting of the live database after the archive is verified.

## 7. Not in scope

Egyptian Tax Authority e-invoicing (`l10n_eg_edi_eta`) is a separate legal integration with its own credentials and
is not installed by this plan. Statutory sign-off of the opening balances is the customer's accountant's decision.
