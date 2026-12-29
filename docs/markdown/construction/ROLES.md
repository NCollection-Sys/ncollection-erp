# Construction: roles

Roles are separate and additive. No Odoo administrator, no workspace Owner and no other application role receives one by itself.

| Role | Prepares | Approves by default | Sees |
|---|---|---|---|
| Reader | - | - | own projects, no prices |
| Site Engineer | measurements, material requests, inspections, site expenses, payment requests, their own site updates | - | own projects, no prices |
| Quality Engineer | inspection plans, inspections, non-conformances | inspection decisions, inspection plans | own projects, no prices |
| Storekeeper | material movements | - | own projects, no prices |
| Procurement Officer | material requests, their draft RFQs | - | own projects, resources, no selling prices |
| Quantity Surveyor | BOQ, contracts, variations, certificates, guarantees and insurance | - | prices, estimates |
| Cost Controller | budgets, remaining cost estimates | - | prices, costs |
| Project Accountant | accounting policy, invoices, custodies, payments, allocations, recognition, guarantees and insurance | - | prices, costs |
| Approver | - | second signature of contracts, variations, certificates; accounting policy | prices |
| Project Manager | everything of a site | first signature of contracts, BOQs, variations, measurements, certificates | own projects, prices, costs |
| Construction Manager | opens projects and contracts | budgets, recognition, everything an Approver may | every project of their companies |
| Construction Administrator | everything above | - | also approval steps, controls, policy |

- The approval steps are data: *Configuration > Approval Steps* (document, order, role, threshold), for a company or one project.
- *Separate construction duties* (*Configuration > Controls*, off by default since 2026-12-29): nobody signs a document they prepared or submitted, and nobody signs two steps of it.
- Paying needs Odoo's own Invoicing role; a Construction role never gives it. The same holds for Purchase and Inventory.
- Company, project membership and field groups are checked by the server for screens, RPC, search, exports, reports, attachments.
