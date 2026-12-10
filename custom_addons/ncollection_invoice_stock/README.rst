NCollection Direct Invoice Stock
================================

Customer invoices and supplier bills that are not linked to a sales or purchase order move real stock,
per company and opt-in (Off / Prepare / Immediate). Never retroactive: documents dated before the day the
mode was switched on never move stock. Never negative: an outgoing transfer without enough stock is left
for the warehouse. Credit notes return the goods. Older documents are listed under Inventory > Reporting >
Direct Invoices Without Stock for review, never moved automatically.

Invoicing before stock (N09 final policy, 19.0.1.4.0)
=====================================================

Setting: Settings › Inventory › Invoices and Bills › **Invoicing before stock** (per company, Workspace
Administrator / Owner). Shown only when the stock mode is not Off.

==================  ===========================================================================================
Policy              What happens when a direct customer invoice asks for more than the warehouse has FREE
==================  ===========================================================================================
Allow (default)     Unchanged behaviour of every existing company: posts; Immediate still never forces a delivery
                    the stock cannot cover (it stays ready for the warehouse).
Warn                Posts; the draft shows the shortfall before posting; the posted invoice is marked
                    **Advance invoice** with the user and the shortfall (field + chatter).
Require stock       Refused with the shortfall listed, unless the user holds the group **Advance invoicing before
                    stock** (given on purpose through a role / profile); then posted and marked as above.
                    A scheduled auto-post is nobody's authorisation: it is held (auto-post off, reason on the
                    document).
==================  ===========================================================================================

Scope: only customer invoices (``out_invoice``) not linked to a sales order (or POS / skip flag), only storable
product lines, only the quantity not already covered by a transfer of the same line, measured against the free
quantity (on hand minus reservations) of the invoice's warehouse. Services, consumables, vendor bills, credit notes
and order-linked lines are never checked. Order-linked documents keep following their order; nothing is moved twice
(existing idempotency per invoice line).

Accounting analysis (no core change)
------------------------------------
Odoo 19 (real-time / Anglo-Saxon) books COGS when the customer invoice is posted and debits the stock account when
the vendor bill is posted; the transfer itself books nothing further. Consequence: between posting and the physical
movement the stock account and the physical stock value differ by exactly the undelivered (or unreceived) quantity
× cost. This module does **not** alter those entries. It:

* lets the company forbid that timing difference for unauthorised users (Require stock);
* makes it visible: shortfall banner on the draft, **Advance invoice** mark on the posted invoice, and a timing banner
  on every posted invoice whose delivery (or bill whose receipt) is still open;
* is proven by tests that measure ``stock account balance − qty on hand × average cost``: −192 after an advance
  invoice of 12 @ 16 with nothing delivered, −48 after 9 delivered with 3 back-ordered, 0 once fulfilled.

Closing / month end: list posted customer invoices with an open delivery (Stock = Awaiting Delivery / Partially
Available) and posted bills with Stock = Awaiting Receipt; their quantity × cost is the timing difference to explain
or accrue. A goods-in-transit / deferred-COGS posting would change Odoo's accounting and needs a separate accounting
decision and approval; it is not built.

The policy is a posting **control**, not a valuation or reconciliation method. It narrows when the timing difference
can arise and records who created it; it does not remove the need to reconcile the stock account with the physical
stock value at every closing.

Limits (r16 review, accepted and documented)
--------------------------------------------
* Free stock = on hand − reservations − the unreserved demand of other direct invoices (Prepare transfers) − what
  earlier invoices of the same posting batch took. It is read without a database lock: two users posting the same
  last units in the same second can both pass. The warehouse still never goes negative (Immediate never forces).
* An invoice line linked to a sales order line follows the order and is not checked; linking one needs sales rights.
* The shortfall message shows the free quantity of the invoice's warehouse to the invoicing user, even without
  Inventory rights (the check needs it; the figures are company-scoped).
* The stock opt-out (``nc_stock_skip``) and the advance trail are written by the server only (create and write).
  The opt-out only stops transfer creation; the posting check ignores it and honours real order links only.
* Where the check runs: on the workflow entry points that post a direct invoice - the Post button
  (``action_post``), the "Post entries" wizard and the auto-post cron (held under Require stock, recorded under
  Warn). The accounting engine's ``_post`` is NOT overridden (FPA §6, ``TestEngineBoundary``); it is private, so
  no client can call it remotely. Server code of another module that called ``_post`` directly on a direct
  invoice would not be checked; no such caller exists in the installed modules today.
* Also checked: the list action "Validate" / journal dashboard (``action_validate_moves_with_confirmation``). A
  hold by the auto-post cron is committed before the engine runs, so a rollback of the cron batch cannot undo it.
* Online payment of a DRAFT direct invoice by a customer (portal) under Require stock is refused like any
  unauthorised posting; customers normally pay posted invoices, so this only affects unusual set-ups.
