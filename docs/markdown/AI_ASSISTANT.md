# The AI assistant

A button in the top bar (Alt+Shift+I) or the round button opens a floating chat window (or a full page). The person asks or says what to do; the assistant looks things up, opens and
filters screens, reads the financial reports, drafts e-mails and prepares records. Module `ncollection_ai` (tenant) + `satellites/ai_gateway` (the only
process that talks to a model provider).

## Rules that do not bend

| Rule | Where it is enforced |
|---|---|
| It has the rights of the person asking, never more (no `sudo` on business data) | `models/assistant_tools.py` |
| Nothing is created or changed before that person confirms a card; the values run are the ones stored with the card, once | `assistant.resolve()` (row lock) |
| No delete, confirm, post, pay or send. An e-mail opens as a draft in the ordinary composer | there is no such tool |
| Settings, users, rights, keys, mail servers and logs are out of reach, also through a dotted field path in a filter | `_DENIED_PREFIXES`, `_path()` |
| Real names, e-mails, phones, IBANs and identity numbers do not leave the database: each request is pseudonymised, the reply re-identified | `models/pii.py` |
| A picture or scanned PDF cannot be pseudonymised; the panel says so beside the file | `assistant.xml` |
| A third-party provider is refused without the platform's permission for that workspace, on every endpoint | gateway, `external_ok` inside the signed body |
| Typed questions are off until a Workspace Administrator switches them on (Settings > AI Assistant). Ready questions for finance roles work without it | `_admit()` |
| Conversations are private to their owner; nobody can write one through the ORM or RPC | ACL + global record rules |

## How a question runs

`ask()` stores the question. The browser then calls `step()` until it answers `more: false`: one request to the gateway plus the tools it asked for, at
most 12 steps (24 with "Think longer"). Each step is its own short request, so the steps are visible, "Stop" is simply not calling again, and no web
worker is held for a whole conversation. A writing tool returns a proposal, the loop waits, and `resolve()` continues it.

Tools: `find_models`, `describe_model`, `search_records`, `group_records`, `read_documents`, `read_discussion`, `open_view`, `open_record`,
`find_screens`, `open_screen`, `describe_screen` (where things are and how they are done, from the person's own menus and forms),
`business_overview`, `accounting_report`, `accounting_checks`, `create_record`, `update_records`, `draft_email`.

## Agents (Settings > Workspace > AI Agents)

Name, instructions, files to answer from, what it may do, who may use it, and optionally a ready request offered while a given kind of record is open.
Two are shipped: Assistant, and Accountant (reads and checks, changes nothing). Editing follows the "AI Assistant" settings level.

## In the rich text editor

"Write with AI" (toolbar and `/`) and Odoo's own "Translate with AI" go through this gateway. Odoo's paid text service is no longer called.

## Gateway

`POST /v1/chat` takes neutral content blocks (`satellites/ai_gateway/chat.py`) and translates them for Claude (Messages API) or OpenAI (Chat
Completions). `NC_AI_PROVIDER`, `NC_AI_API_KEY`, `NC_AI_MODEL`, and optionally `NC_AI_MODEL_DEEP` for "Think longer". The default provider is the
built-in demonstration (`mock`): no model, no cost, nothing leaves; it repeats the workspace's own figures and says so. `/tool <name> {json}` typed to
it calls that tool, which is how the chain is tested without a provider. A question with tools costs several requests: `NC_AI_TOKEN_BUDGET`
and `NC_AI_MAX_REQUESTS` (per workspace and hour) only stop a runaway; the money is limited by the monthly allowance below.

What was already sent is sent again unchanged: Claude ties its thinking to the exact history and refuses an edited one. So the parts that never change
come first (names are numbered in reading order), and where a later search reveals a name that must now be hidden in an earlier message, the gateway
asks Claude to drop the affected thinking (`block_binding`) instead of failing the question.

## The monthly allowance

Dollars per company and calendar month (UTC), decided on the platform, never inside the workspace.

| Where | What |
|---|---|
| Platform > Settings > AI Assistant | the default for every company with the assistant (5 dollars until changed) |
| Tenants > a company > AI Assistant | its own limit, more or less than the default; 0 stops it. "Demo answers only": its data never goes to a real provider |
| Platform > AI Usage | every company with the assistant: used, limit, share, calls. Read every hour, or with "Read Now" |
| Company > Settings > AI Assistant | the same figures for its administrator, read-only |

* **Pushed** by config-sync (`nc_ai_policy`) at once after a change, only to a company that has the application and said it accepts the key. The figures
  come back on the answer of that call: numbers only.
* **A real provider is allowed for a company as soon as it has the application**, unless "Demo answers only" is set. Until a key is entered on the server
  everybody gets the demonstration. When the permission first arrives, free typing is opened with it; the workspace administrator may close it again.
* **Counted** in the company's own database (`ncollection.ai.usage`, written by `usage_ledger.py` with its own cursor: a rolled-back question was still
  paid). The gateway prices each answer (`pricing.py`; a model without a known price is refused). A failure that may be on the bill, or a stream that was
  cut, is booked at the most it could cost.
* **Checked twice**: in `gateway_client._signed`, the one door of every call, and by the gateway, which refuses a call that may cost more than what is
  left. Several questions asked in the same second can pass the limit by the cost of those calls. A call whose connection to the gateway itself breaks is
  not counted. So also set a monthly spend limit in the provider's console: that is the last line.

## The provider's key

One file on the server, `provider.json`, in a folder that only root can read and that is mounted read-only into the gateway at `/run/nc-ai`. It is taken
up, replaced or removed without a restart. It never enters Odoo, git, the environment or a log. `credentials.py` reads the key from its standard input,
asks the provider for the model's page (free) and stores it only when it was accepted:

    docker run --rm -i -v /etc/nc-ai:/run/nc-ai -v <checkout>/satellites/ai_gateway:/app:ro python:3.12-slim python3 /app/credentials.py --model claude-haiku-5-5

`--deep <model>` adds a stronger model for "Think longer"; `--remove` goes back to the demonstration.

## Choosing a model: the exam

`scripts/dev/ai_exam/`: 40 questions in everyday Egyptian Arabic on an invented company (figures, several steps, opening screens, how-to, cards, limits),
asked through the real assistant and marked against what the database says. `seed.py` and `run.py` run in `odoo shell` on a scratch database only;
`report.py` makes the comparison page. `EXAM_REFERENCE=1` plays the known answers: all 40 must pass, or the exam itself is wrong. The marking looks for
facts, not wording: read the answers before deciding. Each question is rolled back.

## Left out on purpose

Web search and image generation (paid services), automatic approval of changes, agents answering e-mail and AI fields or automations that write without a
person's confirmation.

## Proof

`tests/test_assistant.py`, `satellites/ai_gateway/test_*.py`, and `e2e/ai/acceptance_assistant.js` in a browser. No real provider has been called: that
needs a key and the platform's permission.
