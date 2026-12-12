# Payroll — Legal and Regional Capability Status (Owner Directive Four, §6C)

Rule followed: no statutory figure or file format is invented. A capability is **BUILT** only when it computes from
dated parameters that a second payroll manager must verify against the official text before a batch can be approved;
otherwise it is **NOT BUILT** with the exact external dependency. **Nothing here is certified legally compliant**:
that needs a qualified UAE / Egypt payroll professional's sign-off, which this project does not have.

| Capability | Status | What exists | What is needed to finish (external dependency) |
|---|---|---|---|
| UAE end-of-service gratuity (Decree-Law 33/2021 Art. 51) | BUILT, UNVERIFIED | `ncollection_payroll_uae`: 21 / 30 days basic per year by tier, cap, pro-rata, paid on the final payslip; parameters dated and unverified | Professional check of the parameters + the cases the module does not model (unpaid leave days excluded from service, deductions owed by the employee, limited vs unlimited history) |
| UAE WPS (salary file to the bank / MoHRE) | NOT BUILT — BLOCKED | Net pay per employee and a reconciled bank payment exist | The **SIF** layout (EDR / SCR records) published by the UAE Central Bank, plus each company's employer ID (MoHRE establishment ID) and the routing codes of its WPS agent bank. Most banks add their own upload rules; at least one agent bank's spec and a test upload are required. Not invented. |
| GPSSA (UAE / GCC nationals' pension) | NOT BUILT — BLOCKED | Parameter table and deduction rules can carry it | GPSSA's current contribution rates and contribution base for the employee's category (UAE national, GCC national under the GCC extension, by emirate / sector) from GPSSA's official publications; the monthly contribution submission is through GPSSA's portal (no public API known): file / manual dependency. Expatriates are out of scope (no pension; gratuity instead). |
| Leave encashment | NOT BUILT | Time Off balances exist (Odoo `hr_holidays`) | Company policy + UAE Labour Law Art. 29 / Egypt Labour Law rules on paying unused leave at termination (basic vs gross, carry-over caps): needs the professional's rule, then a rule + parameter like gratuity |
| Year-end settlement | NOT BUILT | Payroll Register (pivot) totals by employee / period | Egypt: annual tax reconciliation (Form 4 / annual salary tax settlement) layout from the Egyptian Tax Authority; UAE: no personal income tax, so "year-end" = gratuity accrual / leave provision reports — needs the owner's definition |
| Egypt social insurance (Law 148/2019) | BUILT, UNVERIFIED | `ncollection_payroll_egypt`: employee 11 %, employer 18.75 %, min / max insurable wage, dated parameters | Current-year min / max insurable wage (they change every 1 January) and rates verified against NOSI publications; professional sign-off |
| Egypt salary tax (Law 91/2005 as amended by Law 7/2024) | BUILT, UNVERIFIED | Annualised brackets, personal exemption, high-income phase-out, monthly withholding | Verified current bracket table and exemption from the Egyptian Tax Authority; professional sign-off; the ETA monthly / quarterly return (Form 4) export is NOT built |
| Other statutory deductions | NOT BUILT | Generic deduction rules (loan, advance, unpaid leave) | Per jurisdiction list from the professional (e.g. Egypt Martyrs' Fund 0.05 %, comprehensive health insurance contributions): each needs a source and becomes a parameter + rule |
| Country-specific payroll reports | PARTIAL | Payroll Register (pivot, EN / AR) | WPS SIF (above), Egypt Form 4 / insurance forms, GPSSA schedule: all depend on the official layouts above |

## Production safety in place now

- Payroll is never granted automatically: it is entitled only per tenant / plan through the platform (licence Ring 1 + Ring 2 proved on a real-data copy).
- Every legal value ships **unverified**; a batch that uses one cannot be approved, so no statutory figure reaches a posted entry before a second manager records the official source.
- A posted salary entry is never deleted (reversed instead) and cannot be cancelled once paid.

## Classification

**Payroll (Requirement 4): INCOMPLETE — release blocker for FULL Payroll acceptance.** The software workflow
(employees, contracts, structures, payslips, loans / advances, four-eyes batches, posting, payment, reconciliation,
reversal, register, entitlement, permissions, EN / AR) is built and tested; the statutory part needs the external
inputs above and professional sign-off, which cannot be produced by development alone.
