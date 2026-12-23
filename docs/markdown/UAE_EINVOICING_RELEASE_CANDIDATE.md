# UAE e-invoicing: release candidate of 2026-12-23

Baseline: production `bee8ac6e` on both platforms. Branch `feature/uae-einvoicing-pint-105`; the accepted sandbox state is the tag
`accepted/uae-einvoicing-sandbox-20261223` (`4b3c4ba6`). **Nothing here is deployed, merged or active. Production is NO-GO** until A-Cube's
agreement, the tax review and the owner's approval exist (`UAE_EINVOICING_ACUBE_SANDBOX.md` §5).

## 1. Modules

| Module | Production | Candidate | Installed in production |
|---|---|---|---|
| `ncollection_uae_einvoicing` | 19.0.1.5.0 | 19.0.1.11.0 | nowhere |
| `ncollection_uae_einvoicing_acube` | 19.0.0.1.0 | 19.0.0.5.0 | nowhere |
| `ncollection_account_localization_uae` | 19.0.1.7.0 | 19.0.1.9.0 | UAE workspaces |
| `ncollection_audit` | 19.0.2.7.0 | 19.0.2.7.2 | tenants |
| `ncollection_saas` | 19.0.6.37.0 | 19.0.6.40.0 | the two platform databases |

Installing the engine also installs OCA `queue_job` (already pinned) and `base_sparse_field` (Odoo), and creates one service user without a
password. It gives nobody the activation right.

## 2. What is new since the accepted sandbox state

* **Polling is the operating mode**: intervals and a request limit per company, one pace per A-Cube account, growing and spread waits, recovery
  from the last good position. **Webhooks are off**; only an activation administrator switches them on.
* **Production needs an explicit confirmation** per company, bound to its TIN, environment, account and database.
* **Monitoring**: 21 kinds of alerts in the workspace with what to do, closing by themselves; numbers only on the platform.
* **Late answers of the tax authority**: a warning after 24 hours, an escalation after 72 (both per company), read weekly until day 90. Never shown
  as accepted or refused, never sent again by itself.
* **Who owns a VAT number**: format and ownership are two things; ownership only from a check recorded against the FTA's own site, append-only.
* **Three modes** (Disabled, Sandbox, Production) shown wherever a document is, computed from what the engine obeys.
* **Freight and invoice discounts** of the invoice or the order become document charges and allowances by themselves; the books do not change.
* A discount typed as money is sent with the exact percentage of the books (100 off 3,000 was blocked by its rounded 3.33%).
* Arabic compliance terms aligned with the FTA and MoF pages; the open ones are listed for a native reviewer (`UAE_EINVOICING.md` §14.1).

Unchanged on purpose: accounting entries, vendor bills, invoices of companies without e-invoicing.

## 3. Deployment checklist

Every step needs the owner's release approval first. Balance Cloud first, then Atlas Core.

1. [ ] The commit is the approved one; `make verify-all` and the full suite are green for it.
2. [ ] Secret scan of the range is clean; no evidence folder in the commit.
3. [ ] REQ-001..007 goes first. The merge is prepared on `integration/uae-einvoicing-req`: seven conflicts (three manifests, two `ar.po`, one test
   list, the counts), resolved by rule: higher version, whole translation entries merged against their common ancestor, both test lists.
   **Never join `ar.po` as text**: an entry without its `#. module:` line stops the installation (found by installing the merged system on
   2026-12-23). Repeat it against the commit that is live, then repeat step 1.
4. [ ] Rehearse on copies of the current backup (`RUNBOOK_RELEASE_UPGRADE.md`): accounting, audit, permissions, contacts unchanged.
5. [ ] Final backup of all databases and filestores, checksums verified, restore tested.
6. [ ] Upgrade per database, only what is installed: `-u ncollection_account_localization_uae,ncollection_audit` and, on the platform database,
   `ncollection_saas`. Never `-u all`. Reload the Arabic terms of those modules.
7. [ ] Smoke test; restart; figures equal to the final snapshot.
8. [ ] Separately, `infra/nginx-queue-job-block`: `nginx_block_queue_job.sh check`, `apply`, `check` per platform.
9. [ ] The validators and the runner only when the first pilot company is approved. `NC_ACUBE_ALLOW_PRODUCTION` stays unset until then.
10. [ ] GitHub, both platforms and the local copy show the same commit (`release_sync_check.sh`).

## 4. Rollback

| Situation | Action |
|---|---|
| A company must stop now | *Stop production* on the service provider. What was sent is still followed; nothing new leaves |
| All companies must stop | stop the runner container, unset `NC_ACUBE_ALLOW_PRODUCTION`. Invoicing in Odoo continues; due dates continue too |
| Webhooks cause trouble | *Switch off webhooks*; polling already covers everything |
| An upgrade fails its gate | restore that database and filestore from the final snapshot, code back to `bee8ac6e`, start |
| The release is withdrawn after days | code back is safe only before new data is written: prefer a forward fix. **Do not uninstall the engine once a real document exists**: the archive is a legal record; export the evidence package first |
| Nginx | `nginx_block_queue_job.sh rollback` restores the saved file and reloads |

## 5. Customer onboarding checklist (short form; the full one is `UAE_EINVOICING_PRODUCTION_ONBOARDING.md` §3)

1. [ ] The customer's written authorisation, trade licence, TIN and TRN, checked against the FTA by a person.
2. [ ] The legal entity registered and *Active* at A-Cube; its ID assigned to this company on the server.
3. [ ] UAE e-invoicing in the subscription of this workspace, switched on by an explicit override.
4. [ ] Company data complete; every sales tax mapped, approved by the customer's accountant.
5. [ ] *Responsible for alerts* named; request limit set to the contract's figure.
6. [ ] *Check connection* green within the last day.
7. [ ] An activation administrator confirms production by typing the TIN.
8. [ ] The first document sent with the customer, followed to its last status, recorded.
9. [ ] Two weeks of daily looks at *Monitoring*.
