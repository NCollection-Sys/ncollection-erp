# UAE e-invoicing: hosted demonstration workspaces and dormant deployment

Status 2026-12-23: **plan, nothing executed.** Every step marked 🔒 needs the owner's explicit approval. Guides for the person who tries it:
`UAE_EINVOICING_DEMO_GUIDE.md`, `UAE_EINVOICING_DEMO_GUIDE_AR.md`. Costs: `UAE_EINVOICING_COMMERCIAL.md`.

## 1. The two workspaces

| | Balance Cloud | Atlas Core |
|---|---|---|
| Address | `https://demouae.balancecloud.ae` | `https://demouae.atlas-core.io` |
| Database = tenant key | `demouae` on its own PostgreSQL | `demouae` on its own PostgreSQL |
| Sandbox legal entity | A | B |
| Trades with | the Atlas workspace | the Balance Cloud workspace |

* **`demo-uae` is not possible**: tenant key, subdomain and database name are one word (letters and digits, `^[a-z][a-z0-9]{2,62}$`).
* **No DNS or certificate change**: both wildcards already lead to our server (checked 2026-12-23; both names are free on both platforms).
* **No third legal entity**: the two existing sandbox entities are each other's customer and supplier, so each owner sees both directions.
  The local test databases use the same two identities: they are stopped first, or two workspaces would share one mailbox.
* Synthetic names, TRNs and addresses only. Documents go to A-Cube's sandbox; nothing reaches the FTA.

## 2. What the server gets

Per platform: one runner (up to 1000 MB) and two validators (about 60 MB each in use). Measured 2026-12-23: 3.5 GB of memory free, 37 GB of disk. That
is enough for both; the runner of the second platform starts only after a look at the memory. The runner takes jobs only from databases that have
the module, so no other tenant is opened by it.

Server settings, sandbox only (values are typed by the operator on the server, never in chat, git or a tenant):

| Setting | Demo value |
|---|---|
| `NC_EINVOICE_SECRET_KEY`, `NC_EINVOICE_VALIDATOR_TOKEN` | new random values per platform; a backup of the key is part of the step |
| `NC_ACUBE_ACCOUNT_FILE_SANDBOX` | file readable by the Odoo user only |
| `NC_ACUBE_BINDINGS_FILE_SANDBOX` | database, `database.uuid`, TIN, legal entity of `demouae` only |
| `NC_ACUBE_ALLOW_PRODUCTION` | **not set**: A-Cube's production address stays unreachable |

## 3. Order

1. 🔒 REQ-001..007 is live and stable; the final merge is repeated against that exact commit and all gates are green again.
2. 🔒 Fresh, verified backups of all databases and filestores of both platforms.
3. 🔒 **Balance Cloud, dormant.** Code; then per database only the modules it already has: `ncollection_account_localization_uae`,
   `ncollection_audit`, on the platform database also `ncollection_saas`. The engine is installed **nowhere** by this step.
4. Check: figures before = after, sign-in, invoice print, crons, zero e-invoicing modules installed, zero connections to A-Cube.
5. 🔒 **Atlas Core, dormant**, the same way, only after step 4 is green.
6. 🔒 Nginx: `scripts/deploy/nginx_block_queue_job.sh check | apply | check` for each platform (own approval; own rollback). Before step 7: the
   engine brings `queue_job`, whose routes must not be reachable from outside.
7. 🔒 Create `demouae` on Balance Cloud through *Tenants > New*, country UAE, with Accounting, Sales, Purchase, Inventory, Contacts. UAE books
   verified, then the explicit per-tenant override *UAE e-invoicing: enable*.
8. The operator puts the sandbox login on the server; `einvoice_sandbox_seed.py`, then `einvoice_demo_data.py` (drafts only; a second run
   changes nothing). Polling on, webhooks off.
9. Start validators and runner. *Check connection* must be green, the banner must say *Test documents only*.
10. 🔒 The same for `demouae` on Atlas Core.
11. The ten scenarios of the guide, by us, with evidence; then the addresses and logins go to the owners by a private way.

## 4. Safety that does not depend on people

* Installing or upgrading opens no connection, sends nothing, and enables no company.
* A workspace is *Disabled* until its provider, tax map and check are complete, and *Production* until then is impossible: server switch, role,
  typed TIN, server-side assignment.
* A document belongs to the environment it was prepared in. A provider with documents cannot be switched to another environment.
* The destination addresses are constants of the adapter; redirects are refused.
* Real customer tenants have neither the module nor the override.

## 5. Going back

| Situation | Action | Data |
|---|---|---|
| Stop the demonstration | stop the runner; or *Delete Tenant* `demouae` | only sample data |
| Dormant upgrade fails its gate | restore that database and filestore from step 2, previous commit, start | nothing newer exists: maintenance is still on |
| Nginx | `nginx_block_queue_job.sh rollback` | none |
| Memory too tight | stop the runner of the second platform; demonstrate one after the other | none |
