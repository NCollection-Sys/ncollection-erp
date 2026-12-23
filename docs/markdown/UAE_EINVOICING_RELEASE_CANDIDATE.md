# UAE e-invoicing: release candidate of 2026-12-23

Baseline: production `bee8ac6e` on both platforms. Branch `feature/uae-einvoicing-pint-105`; the accepted sandbox state is the tag
`accepted/uae-einvoicing-sandbox-20261223` (`4b3c4ba6`). **Nothing here is deployed, merged or active. Production is NO-GO** until A-Cube's
agreement, the tax review and the owner's approval exist (`UAE_EINVOICING_ACUBE_SANDBOX.md` §5).

## 1. Modules

| Module | Production | Candidate | Installed in production |
|---|---|---|---|
| `ncollection_uae_einvoicing` | 19.0.1.5.0 | 19.0.1.10.0 | nowhere |
| `ncollection_uae_einvoicing_acube` | 19.0.0.1.0 | 19.0.0.5.0 | nowhere |
| `ncollection_account_localization_uae` | 19.0.1.7.0 | 19.0.1.8.0 | UAE workspaces |
| `ncollection_audit` | 19.0.2.7.0 | 19.0.2.7.2 | tenants |
| `ncollection_saas` | 19.0.6.37.0 | 19.0.6.39.0 | the two platform databases |

Installing the engine also installs OCA `queue_job` (already pinned) and `base_sparse_field` (Odoo), and creates one service user without a
password. It gives nobody the activation right.

## 2. What is new since the accepted sandbox state

* **Polling is the operating mode**: intervals and a request limit per company, one pace per A-Cube account, growing and spread waits, recovery
  from the last good position. **Webhooks are off**; only an activation administrator switches them on.
* **Production needs an explicit confirmation** per company, bound to its TIN, environment, account and database.
* **Monitoring**: 21 kinds of alerts in the workspace with what to do, closing by themselves; numbers only on the platform.
* Arabic compliance terms aligned with the FTA and MoF pages; the open ones are listed for a native reviewer (`UAE_EINVOICING.md` §14.1).

Unchanged on purpose: accounting entries, vendor bills, invoices of companies without e-invoicing.

## 3. Deployment checklist

Every step needs the owner's release approval first. Balance Cloud first, then Atlas Core.

1. [ ] The commit is the approved one; `make verify-all` and the full suite are green for it.
2. [ ] Secret scan of the range is clean; no evidence folder in the commit.
3. [ ] If the REQ-001..007 release went first: merge it, take the HIGHER module versions, bump `ncollection_saas` above both, unite `ar.po`
   and the test list, run `check_doc_counts.py --write`, and repeat step 1. The conflicts measured today are only: the `ncollection_saas` manifest,
   its test list, two `ar.po` files and the counts in `TESTING_STRATEGY.md`.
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
