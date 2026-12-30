# AI Assistant: readiness and live-provider acceptance

Owner decision 2026-12-30: **Claude (Anthropic) is the first real provider**, behind the existing gateway abstraction
(this replaces the choice of OpenAI of 2026-11-16; its adapter stays). No real key, no paid call and no tenant data has been
sent anywhere yet. Until a key is entered on the server, every workspace runs in **Demo** mode, and the screens say so.

## Six readiness states (Workspace Administration > AI Assistant)

| # | State | How it is checked | Fixed by |
|---|---|---|---|
| 1 | Gateway reachable | `GET /healthz` | deployment (compose `ai-gateway`) |
| 2 | Gateway authenticated | signed `POST /v1/auth-check`: identity accepted, provider **not** called, nothing spent | the same `NC_AI_GATEWAY_KEY` on Odoo and on the gateway (an internal service secret, not a provider key) |
| 3 | Business-data tools | read-only topics whose models are installed and readable by this user | install the apps |
| 4 | Real provider | gateway reports a provider other than `mock` | the key file of the gateway (AI_ASSISTANT.md, "The provider's key") |
| 5 | Free-typed questions | `ncollection_ai.enable_free_text_questions` | opened once with 6; after that the Workspace Administrator decides (button on the screen) |
| 6 | External use authorised | `ncollection_ai.external_provider_authorized = True` | the platform: on for a company with the application, off with "Demo answers only" on its form |

Mode: **Unavailable** (1 to 3 not all green), **Demo** (mock provider or 6 not given), **Live** (real provider AND 6).
An ordinary user only ever sees "The AI assistant is not available on this workspace yet. Nothing was sent."

## What a question costs (measured on a copy of `ncollection`, mock provider)

| Question | Input tokens | Output tokens |
|---|---|---|
| Revenue by month | 513 | 71 |
| Bank balance and pending | 579 | 75 |
| Arabic bank balance | 575 | 73 |

A real model answers in prose, so expect roughly 500 to 1,500 input and 150 to 400 output tokens per question.
**Cost per question = input tokens × input price + output tokens × output price**, at the provider's published per-token
prices on the acceptance date (not recorded here: prices change, and a figure in a document would go stale silently).
The monthly allowance in dollars caps the spend per company (AI_ASSISTANT.md, "The monthly allowance"); the gateway's
hourly token budget and rate limit only stop a runaway.

## Models

* **To start:** `claude-haiku-5-5`, the least expensive. The exam (AI_ASSISTANT.md) decides whether `claude-sonnet-5-6` is worth its price.
* **"Think longer" (optional):** a stronger model with `--deep`. The model is configuration, never code; its price must be known.

## What leaves the platform in Live mode

The question, and a context the tenant database builds from **its own** data: aggregate figures (sums by month,
partner, journal, product) read **as the asking user**, with partner names pseudonymised by `ncollection.ai.pii`
before the prompt is built. Never raw records, never another tenant's data (the gateway holds no database credentials
and has no route to Postgres). This is still business data sent to a third party: the owner, and each tenant's terms,
must accept that before state 6 is set.

## Live-provider acceptance checklist

1. At the provider: a key for this platform only, and a monthly spend limit on it.
2. Run the exam on the invented company with that key; choose the model.
3. Enter the key on the server with `credentials.py`; `GET /healthz` of both gateways must report `anthropic`.
4. Give the application to ONE company first; every other company is unaffected until it has the application.
5. There, AI Readiness shows 1 to 6 green. Ask the six standard questions (revenue, expenses, bank and cash, pending,
   reconciliation, top products) in English and Arabic; compare every figure with the corresponding report.
6. Platform > AI Usage shows what it cost; compare with the provider's console. Gateway logs: metadata only.
7. Only then give it to further companies.

## Tests

* Gateway (stdlib, no network): 87 tests, including the OpenAI adapter (selection, key only in the header,
  completion and stream parsing, error type never body) and the auth-check probe (no tokens spent; wrong key,
  forged tenant and unsigned all refused).
* `ncollection_ai`: 215 tests, including the new topics, "revenue = posted invoices, not orders or receipts",
  every topic a bounded `read_group`, readiness unavailable without a gateway, admin-only, and free text refused
  until the backend is ready.
