# Release "twelve" — master requirement tracker

Baseline: `715d2f482c557a31987e0e7ba581298054794c33` (develop = tag release-715d2f48 = local runtime).
Branch: `feature/twelve-requirements` (worktree `C:\nc-work\fifteen`). Production: untouched until explicit approval.

Status values: NOT STARTED · IMPLEMENTING · IMPLEMENTED · TESTED · VERIFIED ON MAIN LOCAL · BLOCKED · COMPLETE.

| ID | Requirement | Root cause | Modules | Accounting impact | Status | Evidence (tests) |
|----|-------------|-----------|---------|-------------------|--------|------------------|
| R01 | SMTP Username/Password for workspace admins | core `groups=base.group_system` on `ir.mail_server.smtp_user/smtp_pass` hid the inputs | ncollection_core | none | TESTED | TestSmtpCredentials (password WRITE-ONLY after review) |
| R02 | One SMTP entry point in Email Marketing settings (IMAP kept) | release four added a second block | ncollection_mass_mailing | none | IMPLEMENTED | view only — browser check pending |
| R03 | Product Image column on printed invoices + Print Setting | not built | branding / account_core / invoice_layout | none | TESTED | TestPrintProductImage |
| R04 | Equity account SelectMenu "label" JS error | core SelectMenu `state.choices` empty for grouped choices | ncollection_core (JS patch) | none | IMPLEMENTED | not reproduced locally (en, admin) — browser check pending |
| R05 | Account groups: New Account / New Group; hierarchy in CoA, Balance Sheet, Summary | native `account.group` is prefix-driven | account_core / account_reports | reporting only | TESTED | TestAccountGroups |
| R06 | Transaction Type Payment / Receipt / Internal Transfer + colours | SQL view exposed the technical source | journal_operations / account_core | none | TESTED | TestBusinessType, TestFinancialAppearance |
| R07 | Mark as Paid after editing a paid payment | reset left the settlement line in place | journal_operations | removes OUR settlement line only (refused once in a bank statement) | TESTED | TestEditAfterPaid |
| R08 | "Reset to Draft" → "Edit" / تعديل | terminology | account_core | none | IMPLEMENTED | browser check pending |
| R09 | No suspense warning when a suspense account is configured | warning unconditional | journal_operations | none | IMPLEMENTED | browser check pending |
| R10 | Automatic VAT net settlement (per-posting net delta, owner decision) | not built | account_core | NEW POSTINGS (opt-in per tax group, from a start date; history never rewritten) | TESTED | TestVatSettlement (13) |
| R11 | VAT Payable / Receivable drilldown | depends on R10 | account_core / account_reports | none | TESTED | test_detail_reconciles_to_the_ledger |
| R12 | Document-centric Audit Log | event-centric list; versions = events | ncollection_audit | none (raw log kept; master metadata outside digest) | TESTED | TestDocumentCentricAudit + full audit suite (127) |

## Test record
- Full CI (ci.yml matrix) on the pre-review code: 4150 tests; baseline 715d2f48 has 3 failures (translation coverage of
  ncollection_saas / e-invoicing strings, TestApprovalGate, TestSystemBrandingSync) — identical here; new failures
  (EngineBoundary, 3 R12, Arabic) fixed and re-run: batch 7 169/170 (remaining = saas baseline + 2 references, fixed).
- Static: flake8 clean, invariants clean, role matrix clean, architecture-guard clean (70 files), doc counts updated.

## Review findings (odoo-reviewer + accounting/security reviewer)
Fixed: VAT position serialised (row touch → retry under REPEATABLE READ); settlement entries refuse draft / delete /
Reverse wizard; payable/receivable must be current accounts; N+1 in posting hook; VAT detail company-scoped and SQL
sums; Mark-as-Paid undo refuses a line already in a bank statement, row-locked, accountant only; SMTP password
write-only (`nc_smtp_pass_input`); account ↔ group company check; R12 version count = history definition; CRLF churn.
Engine boundary: settlement follows `write({'state': 'posted'})`, never an override of `_post` / `_reverse_moves`.
Open (reported, not fixed): branch companies keep a per-branch VAT position; reopening a document whose settlement
date is locked is refused by the lock; Balance Sheet drill without a start date loads full history; a payment's
history shows its journal entry's events to a payment reader.

## Production finding (read-only, not changed)
BC `ahmed` payment 75 (PBNKMR/2026/00038): edited 250 → 240 while its Mark-as-Paid line (−250, move 138) stayed —
needs a separately approved repair.

## Environment
Docker volumes pruned (owner approved, 26.49 GB reclaimed in WSL). Host D: is low on space.
.po files were re-written by the merge tool (long lines unwrapped): content identical, diff noisy.
