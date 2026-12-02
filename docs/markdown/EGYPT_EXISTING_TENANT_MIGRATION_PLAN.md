# Egypt localization of the two existing tenants WITH posted entries — migration plan

Status: **andalus EXECUTED (re-key) and hasan EXECUTED (clean accounting reset) on 2026-12-03** (sections 8–9).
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

## 8. Execution record (2026-12-03, owner's final directive)

**Archive (both tenants).** `/root/nc-backups/egypt-archive-20261203/` (read-only, `SHA256SUMS`): pg dump, filestore, and
the full document / payment / reconciliation extract (JSON). Restored as the READ-ONLY databases `andalus_archive_20261203`
(Balance Cloud) and `hasan_archive_20261203` (Atlas Core), `default_transaction_read_only=on`; restore proven (line count
and debit total equal: andalus 34 / 20,373.00, hasan 25 / 6,960.00). Underscored names are not routable as subdomains.

**`andalus` — DONE (option C, re-key with the original amounts).** Rehearsed on a private Postgres, then applied in
production 23:13:41–23:14:11Z (Balance Cloud odoo stopped 30 s). Steps: one empty POS session (0 orders, no entry) removed;
accounting cleared; `l10n_eg` + chart `eg`; cash journal CSH1 and the POS shop re-created with their original names;
16 documents and 6 payments re-created with their ORIGINAL numbers, dates, partners, amounts and states; 7 reconciliations
re-applied with the original amounts. The 15 % VAT was NOT changed to 14 %: it is kept as the archived tax
"VAT 15% (historical, as issued)" on the Egyptian VAT accounts (no new document can select it). Account mapping:
400000 → 500001 Sales, 600000 → 400028 Others, 500000 → 400001 COGS; receivable / payable / outstanding / VAT to the
Egyptian equivalents. Verification: zero mismatches on name, total, residual and payment state per document; trial balance by
account type and every partner's balance identical to the archive. Platform record: `localization_applied_state = done`.

**`hasan` — BLOCKED (live untouched).** Base currency USD; no `res.currency.rate` exists in the database and the one EGP bill
(BILL/2026/12/0002, 400 EGP) was booked as 400.00 USD, i.e. at an implicit 1:1. No authoritative USD→EGP rate exists, so no
conversion was made. Decision needed from the customer: (a) the amounts were always EGP (re-key at face value), or (b) the
official rate and date to use. Second prerequisite found in rehearsal: an invoice-layout charge type
(`ncollection_invoice_adjustment_type`) references a hasan account, which stops Odoo deleting the old chart; the charge types
must be re-pointed to Egyptian accounts in the clear step before the apply.

Scripts (operator copies on the VPS `/root/`): `eg_extract.py`, `eg_clear.py` (guard: `NC_EG_CLEAR_CONFIRM=<db>`),
`eg_rebuild.py`, `eg_reh.sh` (private rehearsal), `eg_apply.sh` (refuses unless the live books equal the archive).

## 9. hasan — clean accounting reset (owner decision 2026-12-03)

Decision: no USD→EGP conversion, no re-entry of the old amounts, no opening balances; an accounting-only reset to the
same configuration as a new Egyptian company, the history preserved in the archive.

- Before: live books proven equal to `hasan_archive_20261203` (balance hash, 13 moves, last write 2026-12-02 18:07).
- Exports (both tenants, from the archive dumps, read-only + `SHA256SUMS`): `/root/nc-backups/<db>-exports-20261203/` —
  chart of accounts, trial balance, general ledger, partner balances, open items, invoices and bills (+ lines), payments,
  reconciliations, journals, taxes, attachments list: CSV and PDF each; plus the invoice / bill and payment documents as
  PDF (rendered without the letterhead stylesheet: content complete, layout plain).
- Open items carried only in the archive (business meaning NOT erased, listed in `open_items.csv`): supplier احمد حبيب
  payable 3,260.00 USD (BILL/2026/12/0001 2,760 open, BILL/2026/12/0002 400 EGP booked 1:1, plus payment residuals);
  customer حسن credit 1,600.00 USD (advance / over-payment). Re-entering them needs, per item, the confirmed EGP amount.
- Production 23:54:56–23:55:24Z (Atlas odoo stopped 28 s): accounting cleared; the invoice charge type "خدمة نقل" captured,
  removed, then re-created on its own account 630001 "مصروف نقل" (custom account re-created, same code / name / type);
  `l10n_eg` + chart `eg`; bank / cash journals BNK2 "بنك كريدي اجريكول" and CSH1 "الخزينة الرئيسية" re-created EMPTY.
- Verified: EGP / eg / country EG / fiscal EG, l10n_eg installed, 0 pending modules, sales and purchase tax 14 %,
  receivable 102011, payable 201002, 0 broken journal / partner account references, 0 moves; invoice → post → register
  payment workflow proven (INV/2026/00001, 114.00 incl. 14 %, paid) inside a transaction that was rolled back (0 moves after);
  users, groups, partners, products, CRM, attachments, company identity, branding, installed modules and settings unchanged
  (only the derived interface-text cache keys were rebuilt). Platform registry: `localization_applied_state = done`.
