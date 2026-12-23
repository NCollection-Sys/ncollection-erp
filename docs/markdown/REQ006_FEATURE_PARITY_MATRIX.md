# REQ-006 — Invoice / Bill customizations → Quotation, Sales Order, RFQ, Purchase Order

**Status (2026-12-22): every row is DONE, EXISTS or NATIVE. A3 / A5 / A6 / C6 were built after the owner decision of
2026-12-22 (section F.2).** Derived from the source code (branch `feature/req-001-006-owner-mail-settings-docs`, base `bee8ac6e`),
not from the example list in the directive. Every customization that touches invoice or bill lines, totals, forms or
printing is listed. Tests: `test_req006_order_pricing.py`, `test_req006_print_and_layout.py`, `test_req006_workflow.py`.

Legend: **EXISTS** = already on the target document · **GAP** = to build · **N/A** = no legitimate equivalent (reason
given; needs owner review) · **NATIVE** = Odoo already gives the order this, no work.

Sources: `ncollection_account_invoice_layout` (IL), `ncollection_account_core` (AC), `ncollection_branding` (BR),
`ncollection_sale_documents` (SD), `ncollection_purchase_documents` (PD), `ncollection_core` (CO).

## A. Line behaviour and calculations

| # | Feature (invoice / bill source) | Quotation | Sales Order | RFQ | Purchase Order | Planned behaviour / reason |
|---|---|---|---|---|---|---|
| A1 | Money **Discount** column, both ways with Disc. %, fixed vs percentage mode (IL `account_move_line.py` `nc_discount_mode/fixed/percent/amount`) | DONE | DONE | DONE | DONE | Same fields on `sale.order.line` / `purchase.order.line`; the order keeps Odoo's own `discount` (%) as the booked value, so invoicing (`_prepare_invoice_line`) carries it unchanged. Shared solver moved to a mixin, no second formula. |
| A2 | Editable **Amount** and **Total incl. Tax** solving the unit price with Odoo's tax engine (IL `nc_amount`, `nc_total_incl`, `_onchange_nc_amount/_total_incl`) | DONE | DONE | DONE | DONE | Same onchanges through `account.tax._add_tax_details_in_base_line` (the engine orders already use). |
| A3 | Discount-vs-tax timing (IL `nc_discount_tax_timing`, company calculation rules `calculation_rules.py`) | DONE | DONE | DONE | DONE | The rule places the DOCUMENT-level discount: before tax (a line that follows the product taxes) or after tax (a line without tax). Same company setting as the invoice. |
| A4 | **Total Discount / Total After Discount** above Untaxed Amount (IL `account_move.py` `nc_total_discount`, `nc_total_after_discount`) | DONE | DONE | DONE | DONE | Computed from the order lines; shown in the form and the PDF. |
| A5 | **Charges & discounts of the document** (freight, global discount...: `ncollection.invoice.adjustment(.type)`, booked as real lines on their own account and taxes) | DONE | DONE | DONE | DONE | Same definitions, one shared calculation (`adjustment_math.py`); each charge is its own order line (`ncollection_sale_charges`, `ncollection_purchase_charges`). |
| A6 | Live recalculation while editing (`_onchange_nc_adjustments`) | DONE | DONE | DONE | DONE | Percentages follow the lines while editing (`_onchange_nc_charges`) and are booked when the order is saved. |
| A7 | Posted / locked document is never re-priced | DONE | DONE | DONE | DONE | Equivalent: confirmed / locked / done orders refuse A1–A5 edits (`state` + `locked`). |
| A8 | Sections and notes on lines | NATIVE | NATIVE | NATIVE | NATIVE | Odoo `display_type` line_section / line_note on all four. |
| A9 | Free line order (handle), preserved on save / PDF | NATIVE | NATIVE | NATIVE | NATIVE | `sequence` handle; carried to the invoice by Odoo's `_prepare_invoice_line` (sequence). Tested to the invoice and to the bill (`test_req006_order_pricing`, `test_req006_workflow`). |
| A10 | Placeholder lines: a NEW document opens with N real editable lines (IL `placeholder_lines.py`, `empty_lines`) | DONE | DONE | DONE | DONE | `empty_lines` of the Form Layout `sale_order` / `purchase_order`; an untouched line is never stored (`nc.order.form.mixin`). |
| A11 | Product image on lines (IL `nc_product_image`, `image_width_mm/height_mm`) | DONE (form) | DONE (form) | DONE (form) | DONE (form) | Form column + PDF column (see C5). |

## B. Forms and personal layout

| # | Feature | Quotation | Sales Order | RFQ | Purchase Order | Planned behaviour / reason |
|---|---|---|---|---|---|---|
| B1 | **Arrange columns** (drag / arrows; company default + per-user override: `ncollection.invoice.column.pref`, `column_arrange.js`) | DONE | DONE | DONE | DONE | Manage Columns (`list_columns.js`): show, pin, width, order, company default + personal; columns the document needs cannot be hidden. |
| B2 | Centred line headers (IL scss) | DONE | DONE | DONE | DONE | Same stylesheet class on order line lists. |
| B3 | **Form Layout & Field Management** (`ncollection.form.layout`: labels, shown / hidden, order, defaults of NEW documents, tabs) | DONE | DONE | DONE | DONE | One layout per form: a quotation BECOMES the sales order (an RFQ the purchase order), so two layouts would move fields on confirmation. |
| B4 | Duplicate (always a new draft) | EXISTS (SD) | EXISTS (SD) | EXISTS (PD) | EXISTS (PD) | — |
| B5 | Files / attachments paperclip column | EXISTS (`ncollection_sale_attachments`) | EXISTS | EXISTS (PD) | EXISTS (PD) | — |
| B6 | Customer / Vendor role badges | EXISTS (SD mixin) | EXISTS | EXISTS (PD mixin) | EXISTS | Tested in both modules. |

## C. Printing

| # | Feature | Quotation | Sales Order | RFQ | Purchase Order | Planned behaviour / reason |
|---|---|---|---|---|---|---|
| C1 | View / Preview = the very PDF Print produces (`nc.document.print.mixin`) | EXISTS (SD) | EXISTS (SD) | EXISTS (PD) | EXISTS (PD) | — |
| C2 | Document types (paper, stamps scope) | EXISTS (SD `doc_type_sales_quotation`, `doc_type_sales_order`) | EXISTS | EXISTS (PD `doc_type_purchase_rfq`) | EXISTS (PD `doc_type_purchase_order`) | — |
| C3 | Document Stamps on the PDF | EXISTS (BR, by document type) | EXISTS | EXISTS | EXISTS | Tested on the printed PDF of both modules (`stamps_on`). |
| C4 | **Per-document Print Settings** (`ncollection.move.print.setting`: title, header / footer text, colours, font, paper, orientation, show quantity / unit price / discount / taxes / product image / bank details / payment terms / notes, stamp mode, language, direction) + Print Template + "reaches every company layout" (AC `print_settings_any_layout.xml`) | DONE | DONE | DONE | DONE | `ncollection.sale.print.setting` / `ncollection.purchase.print.setting` on the shared `nc.print.setting.mixin` (core), under every company layout. Not offered: bank details, payment reference and payment history (an order has none). Default print language stays the partner's. |
| C5 | Product image column on the PDF (IL `invoice_product_image.xml`) | DONE | DONE | DONE | DONE | Image column and size from Print Settings or the Print Template; section totals stay under Amount. |
| C6 | Charges & discounts section on the PDF (IL `invoice_adjustments.xml`) | DONE | DONE | DONE | DONE | The invoice section itself (`nc_charges_section`) on the quotation, sales order, purchase order and customer / supplier portal; an RFQ names the charges without amounts. |
| C7 | Custom print title (AC `nc_print_title_enabled`, `invoice_title.xml`) | DONE | DONE | DONE | DONE | Same two fields on orders. |
| C8 | Discount summary on the PDF (A4) | DONE | DONE | DONE | DONE | With A4. |

## D. Not applicable (needs owner review before closing)

| # | Invoice feature | Why it has no order equivalent |
|---|---|---|
| D1 | Payment status (Unpaid / Partially Paid / Overdue / Paid in Full / Overpaid: AC `account_move_status.py`) and payment history on the PDF | An order is not a receivable / payable: it has no residual, due date or reconciliation. The order already shows Odoo's invoice status; its invoices carry the payment status. |
| D2 | Payment allocation, Print Receipt | Payments reconcile against journal items, never against an order. |
| D3 | Invoice amount audit (`ncollection_account_audit`) | Audits the BOOKED amounts of `account.move`; an order is not booked. Order changes are tracked by Odoo's chatter tracking. |
| D4 | VAT net settlement, UAE e-invoicing, TRN on invoices | Ledger / fiscal documents only. (E-invoicing is out of scope of this release by directive.) |
| D5 | Direct invoice moves stock (`ncollection_invoice_stock`) | Orders already move stock through Odoo's own pickings; this module exists precisely for invoices WITHOUT an order. |

## E. Flow invariants to prove once A–C are built

Quotation → Sales Order → Invoice and RFQ → Purchase Order → Vendor Bill: line order, sections / notes, discounts (money
and %), charges (invoiced once under partial invoicing), taxes, rounding, analytic distribution, down payments, stock
moves and receipts, credit notes; old documents unchanged; PDF order and amounts equal the form.

## F. Financial rules and open decisions

**F.1 Money discount on a line invoiced in parts (implemented; one cumulative rule).** An order line's money discount
belongs to its full ordered quantity. After any invoice, bill, return or credit note the documents together carry
`fixed x (net invoiced quantity / ordered quantity)`, rounded once and never more than the whole discount; each new line
gets the difference to what the earlier, non-cancelled ones already carry. Consequences, each covered by a test:

- the shares always add up to the order's discount to the cent (1+1+1 of 100.00 gives 33.33 / 33.34 / 33.33), also for a
  0.05 discount over ten invoices, and the last invoice can always be created;
- a return gives back its own share (3 x 100, discount 100, one returned: credit 66.67, in Sales and in Purchase), and a
  partial credit note does the same;
- changing the quantity of a DRAFT invoice line that came from an order takes the share of the new quantity
  (`nc_discount_from_order`), in the form too; a discount the user typed on the invoice is left alone;
- earlier bills in another currency or another unit of measure are converted before they are counted;
- the order quantity cannot be reduced below what the discount needs (a line of zero quantity is allowed), and Odoo's own
  recomputation of Disc.% (pricelist, vendor price) no longer turns a money discount into a percentage;
- receipts are valued with the exact discount, not with the 2-decimal percentage.

A percentage discount needs no rule: Odoo already carries the percentage.

**F.2 Document-level charges and discounts on orders (A3 / A5 / A6 / C6): decided and built.** Owner decision
(2026-12-22): a charge is its OWN ORDER LINE. The rules (what each invoice carries, when a value is final, what is
refused) are in `INVOICE_LAYOUT_AND_CALCULATIONS.md` section 4b; the tests are `ncollection_sale_charges` and
`ncollection_purchase_charges`.
