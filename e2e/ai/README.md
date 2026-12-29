# AI assistant - browser acceptance

`fixtures/run_ai_web.sh up` builds a **private** stack (own Postgres container, the repo's mock-provider `satellites/ai_gateway`, Odoo from this
working tree) on its own Docker network and publishes Odoo on `127.0.0.1:8169`. It uses neither the shared database server nor any shared
service, no external AI provider can be reached (provider `mock`), and the gateway signing key is generated per run and kept only in the
environment of the two disposable containers. `OCA_DIR` defaults to `<repo>/oca` (mounted read-only). `run_ai_web.sh clean` removes everything.

`acceptance_assistant.js` opens the panel and checks: it fits the screen, an answer with its steps, a card that saves nothing until it is confirmed
(cancel, then confirm: exactly one record), hostile text shown as text, a password refused with the text kept, no page errors. Run it for
`light|dark`, `en_US|ar_001` and widths 1440 / 390.

Run: `bash fixtures/run_ai_web.sh up`, switch typed questions on (Settings > AI Assistant), `NC_DB=... NC_PASSWORD=... node acceptance_assistant.js`, then
`bash fixtures/run_ai_web.sh clean`.
