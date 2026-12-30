#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI gateway satellite — the single choke point for every LLM call (P5-T02 / #59).

WHAT THIS PROCESS IS, AND IS NOT
--------------------------------
It is the ONLY component on the platform permitted to call an LLM provider
(ARCHITECTURE_SECURITY §11). It holds the provider API keys.

It holds **no database credentials at all** — not the admin DB's, not any
tenant's. That is the whole point of the satellite topology
(ARCHITECTURE_DATA_PLATFORM §10.4: "it receives context, never fetches it"), and
it is what lets §11's "no tenant DB makes an outbound call" survive a feature
that is outbound traffic carrying tenant business data. Context arrives already
built and already PII-sanitised, from the tenant database that owns it and
cannot read any other.

If you are about to give this process a database connection: don't. The design
considered it (AI_PLATFORM_DESIGN §1.2, Option B) and rejected it as trading one
security control for a worse one.

LOGGING IS METADATA ONLY — NEVER BODIES
---------------------------------------
§11 is explicit, and it is consistent with the ncollection_auth retention stance
(#219/#261). Prompts and completions are tenant business content; this process
must not persist them anywhere, including in an exception trace. Provider errors
are therefore reduced to a status code before they are ever logged, because a
provider's error body can echo the prompt back.

RUN
    NC_AI_PROVIDER=mock python3 gateway.py        # default; reaches nothing
    NC_AI_PROVIDER=anthropic NC_AI_API_KEY=... python3 gateway.py
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import credentials  # noqa: E402
from chat import BadChat, check_chat, estimate_tokens  # noqa: E402
from limits import (  # noqa: E402
    BudgetExceeded, BudgetLedger, CircuitBreaker, CircuitOpen, RateLimited,
    TenantLimits,
)
from pricing import Pricing, UnknownPrice  # noqa: E402
from providers import ProviderError, build_provider  # noqa: E402
# A database name under db_filter=^%d$ — see the check in do_POST.
# fullmatch(), NOT match(). Python's `$` matches end-of-string OR immediately
# before a single trailing newline, so `match()` accepted "acme\n" — a value
# this gate's own error message disclaims, from a stock JSON body.
#
# THIS IS THE THIRD TIME THIS WEEK. The PII filter shipped the same anchor
# blindness twice (c309d52 trailing \b, 54e3e71 the inner guard one level in).
# Anchors in this codebase mean less than they look like they mean: prefer
# fullmatch()/lookarounds over trusting ^...$ or \b.
# A tenant is an Odoo database name. Odoo itself allows letters, digits, '_', '-' and '.', and real fixtures use '_'
# (ncollection_demo). This gate accepts the SAFE subset: ASCII letters/digits, plus '_' after the first character.
# Hyphen and dot stay refused (Postgres quoting / hostname and path ambiguity). The widening is safe because
# identity is proven by the HMAC under a key derived from this exact string (KDF_LABEL || tenant, fixed prefix, so no
# two distinct names share a key); the regex only bounds the per-tenant dictionaries and rejects hostile text.
_TENANT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_]{0,62}")

from tenant_auth import (  # noqa: E402
    HEADER_SIGNATURE, HEADER_TIMESTAMP, verify,
)

# Structured JSON logs, per the satellite contract (§10: "health endpoint,
# structured JSON logs, restart-safe, resource-limited").
logging.basicConfig(
    level=os.environ.get("NC_AI_LOG_LEVEL", "INFO"),
    format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":%(message)s}',
)
_log = logging.getLogger("ai_gateway")

MAX_REQUEST_BYTES = 256 * 1024   # a prompt is text; anything larger is a bug or an attack
MAX_CHAT_BYTES = 24 * 1024 * 1024  # a conversation may carry pictures and PDFs
EXTERNAL_PROVIDERS = ("anthropic", "openai")   # third parties: the workspace needs the platform's permission
DEFAULT_MAX_TOKENS = 1024


def _limits_from_env(env: dict) -> TenantLimits:
    """Budgets are configuration, not constants — §4 calls the shipped numbers
    'calibration starting points' expected to be tuned against real usage."""
    return TenantLimits(
        token_budget=int(env.get("NC_AI_TOKEN_BUDGET", 100_000)),
        max_requests=int(env.get("NC_AI_MAX_REQUESTS", 60)),
        window_seconds=int(env.get("NC_AI_WINDOW_SECONDS", 3600)),
    )


class AllowanceExhausted(RuntimeError):
    """What is left of the workspace's monthly allowance does not cover this call."""


def _may_be_billed(exc: ProviderError) -> bool:
    """Did the provider possibly do the work although no answer came? A refusal (HTTP status) and a connection that
    was never made cost nothing; a deadline or an answer cut in the middle may be on the bill."""
    text = str(exc)
    return "returned HTTP" not in text and ("unreachable" not in text or "timed out" in text or "Timeout" in text)


class Gateway:
    """Provider + controls. Separated from the HTTP layer so it is testable
    without binding a socket."""

    def __init__(self, env: dict | None = None) -> None:
        env = os.environ if env is None else env
        self._breakers: dict[str, CircuitBreaker] = {}
        self._breakers_lock = threading.Lock()
        self._env = dict(env)
        self._credentials = credentials.path_of(env)
        self._stamp = None
        self._reload_lock = threading.Lock()
        self._use(self._env)
        self.reload()
        self.ledger = BudgetLedger(_limits_from_env(env))

        # The platform master from which every tenant's key is DERIVED (#373).
        # Empty means unconfigured, and this fails CLOSED — see _authenticated().
        self.auth_master = env.get("NC_AI_GATEWAY_KEY", "")

        # PER TENANT, not one shared instance (#373). A shared breaker meant one
        # tenant's provider failures opened the circuit for EVERYONE, so a single
        # workspace could 503 the whole platform — and before authentication, a
        # forged tenant could do it deliberately while hiding the true source.
        # Isolation of failure is the same argument as isolation of budget.
        self._breaker_settings = {
            "failure_threshold": int(env.get("NC_AI_BREAKER_THRESHOLD", 5)),
            "reset_seconds": float(env.get("NC_AI_BREAKER_RESET", 60)),
        }

        # A budget smaller than one default request's WORST CASE refuses every
        # caller that does not set max_tokens explicitly — with "budget
        # exhausted" on the very first request, which reads like a quota problem
        # rather than the misconfiguration it is. The check reserves
        # prompt + max_tokens up front (a ceiling charged only on success is not
        # a ceiling), so this is inherent, not incidental.
        #
        # A warning, not a hard failure: a deliberately small budget is
        # legitimate for a restricted tier whose callers pass small max_tokens.
        # Found by the #59 proof script, which set a 60-token budget and could
        # not complete a single default request.
        budget = self.ledger.usage("_startup_probe")["token_budget"]
        if budget < DEFAULT_MAX_TOKENS:
            _log.warning(json.dumps({
                "event": "config_warning",
                "detail": ("NC_AI_TOKEN_BUDGET (%d) is below the default "
                           "max_tokens (%d): any request that does not set "
                           "max_tokens explicitly will be refused as budget-"
                           "exhausted on its first call"
                           % (budget, DEFAULT_MAX_TOKENS)),
            }))

    def _use(self, env: dict) -> None:
        provider = build_provider(env)
        model, deep = getattr(provider, "_model", ""), provider.deep_model
        pricing = Pricing([model, deep], env) if provider.name in EXTERNAL_PROVIDERS else None
        # one assignment: a request that is being served keeps the pair it started with
        self.active = (provider, pricing)

    @property
    def provider(self):
        return self.active[0]

    @provider.setter
    def provider(self, provider):
        self.active = (provider, self.active[1])

    def reload(self) -> None:
        """Take up a credentials file that appeared, changed or went away. What is in it is never logged."""
        found = credentials.stamp(self._credentials)
        if found == self._stamp:
            return
        with self._reload_lock:
            if found == self._stamp:
                return
            self._stamp = found
            try:
                self._use(credentials.merged(self._env, self._credentials) if found else self._env)
            except (OSError, ValueError, ProviderError) as exc:
                # a JSON error quotes what it read: its kind is enough
                reason = str(exc) if type(exc) in (UnknownPrice, ProviderError) else type(exc).__name__
                _log.error(json.dumps({"event": "credentials_refused", "detail": reason}))
                return
            with self._breakers_lock:
                self._breakers.clear()   # failures of the previous key say nothing about this one
            _log.info(json.dumps({"event": "credentials", "provider": self.provider.name,
                                  "model": getattr(self.provider, "_model", "")}))

    @staticmethod
    def cost(active, input_tokens: int, output_tokens: int, deep: bool = False) -> float:
        """Dollars. The demonstration costs nothing."""
        provider, pricing = active
        if pricing is None:
            return 0.0
        return pricing.cost(provider.deep_model if deep and provider.deep_model else provider._model,
                            input_tokens, output_tokens)

    def reserve(self, active, allowance, input_tokens: int, max_tokens: int, deep: bool = False) -> float:
        """The most this call can cost. Refused when the workspace has less than that left for the month."""
        most = self.cost(active, input_tokens, max_tokens, deep)
        if active[1] is not None and most > allowance:
            raise AllowanceExhausted("the call may cost more than what is left")
        return most

    def breaker_for(self, tenant: str) -> CircuitBreaker:
        """This tenant's breaker, created on first use (#373).

        Unbounded in principle; bounded in practice by the tenant count, which
        is the same bound BudgetLedger already accepts for the same reason. A
        breaker is a few counters — the memory is not the concern, and evicting
        one would discard exactly the state it exists to remember.
        """
        with self._breakers_lock:
            breaker = self._breakers.get(tenant)
            if breaker is None:
                breaker = CircuitBreaker(**self._breaker_settings)
                self._breakers[tenant] = breaker
            return breaker

    def open_circuit_count(self) -> int:
        """How many tenant breakers are not closed. Names no tenant."""
        with self._breakers_lock:
            breakers = list(self._breakers.values())
        return sum(1 for b in breakers if b.state != "closed")

    def authenticated(self, tenant: str, timestamp: str, body: bytes,
                      signature: str) -> bool:
        """Verify the caller may claim to be `tenant`.

        FAILS CLOSED when the master is unset. The alternative — run
        unauthenticated and log a warning — is how #373 existed in the first
        place, and a warning in a satellite's log is not a control. A
        deployment that has not configured the key gets a clear 503 rather than
        a quietly open door.
        """
        if not self.auth_master:
            return False
        return verify(self.auth_master, tenant, timestamp, body, signature)

    def complete(self, tenant: str, prompt: str, max_tokens: int, allowance: float = 0.0) -> dict:
        """The one path to a provider. Returns a JSON-able dict.

        Order matters. The breaker is consulted before the budget so a provider
        outage does not silently burn a tenant's allowance on calls that cannot
        succeed.
        """
        active = self.active
        breaker = self.breaker_for(tenant)
        breaker.before_call()

        # ~4 chars/token, matching the mock's estimate. Checking BEFORE the call
        # is what makes the ceiling real: charging only on success would let one
        # very large request blow straight through it.
        estimated = max(1, len(prompt) // 4) + max_tokens
        self.ledger.check(tenant, estimated)
        most = self.reserve(active, allowance, max(1, len(prompt) // 4), max_tokens)

        started = time.monotonic()
        try:
            completion = active[0].complete(prompt, max_tokens)
        except ProviderError as exc:
            breaker.record_failure()
            exc.cost_usd = most if _may_be_billed(exc) else 0.0
            raise
        breaker.record_success()

        self.ledger.record(tenant, completion.total_tokens)
        elapsed_ms = int((time.monotonic() - started) * 1000)

        # METADATA ONLY. No prompt, no completion text — see the module docstring.
        _log.info(json.dumps({
            "event": "completion",
            "tenant": tenant,
            "provider": completion.provider,
            "model": completion.model,
            "input_tokens": completion.input_tokens,
            "output_tokens": completion.output_tokens,
            "elapsed_ms": elapsed_ms,
        }))

        return {
            "text": completion.text,
            "usage": {
                "input_tokens": completion.input_tokens,
                "output_tokens": completion.output_tokens,
                "total_tokens": completion.total_tokens,
                "cost_usd": self.cost(active, completion.input_tokens, completion.output_tokens),
            },
            "provider": completion.provider,
            "model": completion.model,
        }

    def chat(self, tenant: str, payload: dict, max_tokens: int, allowance: float = 0.0) -> dict:
        """One turn of a conversation with tools: the same admission, order and accounting as `complete`."""
        system, messages, tools = check_chat(payload)
        breaker = self.breaker_for(tenant)
        breaker.before_call()
        size, deep, active = estimate_tokens(system, messages, tools), bool(payload.get("deep")), self.active
        self.ledger.check(tenant, size + max_tokens)
        most = self.reserve(active, allowance, size, max_tokens, deep)
        started = time.monotonic()
        try:
            reply = active[0].chat(system, messages, tools, max_tokens, deep)
        except ProviderError as exc:
            breaker.record_failure()
            exc.cost_usd = most if _may_be_billed(exc) else 0.0
            raise
        breaker.record_success()
        self.ledger.record(tenant, reply.total_tokens)
        _log.info(json.dumps({
            "event": "chat", "tenant": tenant, "provider": reply.provider, "model": reply.model,
            "input_tokens": reply.input_tokens, "output_tokens": reply.output_tokens, "stop": reply.stop_reason,
            "elapsed_ms": int((time.monotonic() - started) * 1000)}))
        return {"content": reply.content, "stop_reason": reply.stop_reason, "provider": reply.provider,
                "model": reply.model, "usage": {"input_tokens": reply.input_tokens,
                                                "output_tokens": reply.output_tokens,
                                                "total_tokens": reply.total_tokens,
                                                "cost_usd": self.cost(active, reply.input_tokens,
                                                                      reply.output_tokens, deep)}}

    def begin_stream(self, tenant: str, prompt: str, max_tokens: int, allowance: float = 0.0):
        """Admit a streamed completion and return its event generator.

        ALL admission happens HERE, before the caller sends a single header: the
        breaker, then the budget ceiling - the same order and the same estimate as
        `complete`, so a refused stream is an ordinary 429/503 the client can read,
        never a 200 that dies half-way. Raises exactly what `complete` raises.
        """
        breaker = self.breaker_for(tenant)
        breaker.before_call()
        estimated = max(1, len(prompt) // 4) + max_tokens
        self.ledger.check(tenant, estimated)
        active = self.active
        most = self.reserve(active, allowance, max(1, len(prompt) // 4), max_tokens)
        return self._stream_events(tenant, breaker, prompt, max_tokens, active, most)

    def _stream_events(self, tenant, breaker, prompt, max_tokens, active, most):
        """Yield `{"start": True, "reserve_usd": n}`, `{"delta": text}` items, then one `{"done": True, ...}`.

        The first line says the most the answer can cost: a workspace whose stream is cut before `done` books that,
        since it never learns the real figure.

        Usage is charged once, at the end, from the provider's own final count. A
        stream that ends early (the caller closed it, or the provider failed
        part-way) is charged the ESTIMATE for what was produced - never nothing,
        or cancelling every stream after its first chunk would be free model use.
        """
        started = time.monotonic()
        completion = None
        produced = 0
        try:
            yield {"start": True, "reserve_usd": most}
            for item in active[0].stream(prompt, max_tokens):
                if isinstance(item, str):
                    produced += len(item)
                    yield {"delta": item}
                else:
                    completion = item
        except ProviderError:
            breaker.record_failure()
            raise
        finally:
            if completion is None:
                # Abandoned (the caller closed the stream) or failed part-way: the provider still generated what
                # was produced. Charging nothing would let a client cancel every stream after the first chunk and
                # use the model for free, so the estimate (~4 chars/token, as everywhere) is charged.
                self.ledger.record(tenant, max(1, len(prompt) // 4) + produced // 4)
        if completion is None:
            breaker.record_failure()
            raise ProviderError("provider stream ended without a final result")
        breaker.record_success()
        self.ledger.record(tenant, completion.total_tokens)
        _log.info(json.dumps({
            "event": "completion_stream",
            "tenant": tenant,
            "provider": completion.provider,
            "model": completion.model,
            "input_tokens": completion.input_tokens,
            "output_tokens": completion.output_tokens,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }))
        yield {
            "done": True,
            "usage": {
                "input_tokens": completion.input_tokens,
                "output_tokens": completion.output_tokens,
                "total_tokens": completion.total_tokens,
                "cost_usd": self.cost(active, completion.input_tokens, completion.output_tokens),
            },
            "provider": completion.provider,
            "model": completion.model,
        }


class Handler(BaseHTTPRequestHandler):
    """Two endpoints. A gateway with more surface than it needs is a gateway
    with more surface to get wrong."""

    gateway: Gateway = None          # injected by serve()
    server_version = "nc-ai-gateway"
    sys_version = ""                 # do not advertise the Python version

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_stream(self, tenant: str, events) -> None:
        """Write the events as NDJSON, one flushed line each.

        Headers go out only after admission succeeded (the caller built the
        generator first), so every refusal is a normal status code. After that
        the status is already 200, so a provider failure mid-answer is reported
        IN-BAND as `{"error": ...}` - the consumer treats any stream that does
        not end in `done` as failed. Connection: close, no content-length.
        """
        self.send_response(200)
        self.send_header("content-type", "application/x-ndjson")
        self.send_header("cache-control", "no-store")
        self.send_header("connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for event in events:
                self.wfile.write(json.dumps(event).encode("utf-8") + b"\n")
                self.wfile.flush()
        except ProviderError as exc:
            _log.warning(json.dumps({"event": "provider_error",
                                     "tenant": tenant, "detail": str(exc)}))
            self.wfile.write(json.dumps({
                "error": "ai_provider_error",
                "message": "The AI provider returned an error."}).encode("utf-8") + b"\n")
        except (BrokenPipeError, ConnectionResetError):
            events.close()   # the caller went away; stop pulling from the provider

    def _drain(self, remaining: int) -> None:
        """Read and discard a bounded number of body bytes.

        Never accumulates: the whole point is to let the client finish writing
        so the response is delivered cleanly, not to buffer what was sent.
        """
        while remaining > 0:
            chunk = self.rfile.read(min(8192, remaining))
            if not chunk:
                return
            remaining -= len(chunk)

    def log_message(self, fmt, *args):  # noqa: D102
        # Silence BaseHTTPRequestHandler's stderr access log: it would print the
        # request line, and this process must not emit anything that could carry
        # tenant content. Real events are logged structurally above.
        return

    def do_GET(self):  # noqa: N802
        self.gateway.reload()
        if self.path == "/healthz":
            self._send(200, {
                "status": "ok",
                "provider": self.gateway.provider.name,
                # Breakers are per tenant now (#373), so there is no single
                # "the" circuit. Report how many are not closed — the useful
                # operational signal, and it names no tenant, keeping /healthz
                # free of tenant content.
                "circuits_open": self.gateway.open_circuit_count(),
                "authenticated": bool(self.gateway.auth_master),
            })
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if self.path not in ("/v1/complete", "/v1/stream", "/v1/auth-check", "/v1/chat"):
            self._send(404, {"error": "not found"})
            return
        streaming = self.path == "/v1/stream"
        # A READINESS probe: proves the workspace's signed identity is accepted, and says which provider answers,
        # WITHOUT calling it (no tokens, no cost, no content). The prompt is not needed and not read.
        auth_check = self.path == "/v1/auth-check"
        chatting = self.path == "/v1/chat"
        limit = MAX_CHAT_BYTES if chatting else MAX_REQUEST_BYTES

        try:
            length = int(self.headers.get("content-length") or 0)
        except ValueError:
            self._send(400, {"error": "invalid content-length"})
            return
        if length <= 0 or length > limit:
            # DRAIN BEFORE REFUSING. Answering while the client is still writing
            # makes the kernel reset the connection, and the caller sees an
            # opaque "connection reset by peer" instead of the 413 that tells
            # them what is wrong. Caught by test_a_huge_body_is_refused.
            #
            # Draining is bounded: at most one MAX_REQUEST_BYTES beyond the
            # limit, so an absurd content-length still cannot make this process
            # read forever.
            self._drain(min(length, limit * 2))
            self._send(413, {"error": "request body must be 1..%d bytes"
                                      % limit})
            return

        try:
            raw_body = self.rfile.read(length)
            payload = json.loads(raw_body.decode("utf-8"))
            tenant = str(payload["tenant"])
            prompt = str(payload.get("prompt") or "") if auth_check or chatting else str(payload["prompt"])
            max_tokens = int(payload.get("max_tokens", DEFAULT_MAX_TOKENS))
            # What the workspace has left for the month, in dollars, inside the signed body. Missing: nothing.
            allowance = float(payload.get("allowance_usd") or 0.0)
            if not 0.0 <= allowance < 1e9:   # also refuses NaN
                raise ValueError
        except (ValueError, KeyError, TypeError):
            # No echo of what was sent — the body is tenant content.
            self._send(400, {"error": "body must be JSON with 'tenant' and 'prompt'"})
            return
        if not tenant or (not prompt and not auth_check and not chatting):
            self._send(400, {"error": "'tenant' and 'prompt' must be non-empty"})
            return

        # A tenant IS a database name here, and CLAUDE.md fixes that shape:
        # "tenant key === subdomain === database name, always". ALPHANUMERIC
        # ONLY -- db_filter=^%d$ routes a subdomain to the database of the same
        # name, underscores are invalid in hostnames and hyphens need Postgres
        # quoting. Adding this check immediately exposed that the proof script
        # was probing with `probe-a`, a name no real tenant could ever have.
        # Enforcing it is input hygiene, and it also bounds the per-tenant
        # breaker/ledger dicts: without it, anyone holding the master could mint
        # unlimited distinct tenant strings and grow both without limit.
        if not _TENANT_RE.fullmatch(tenant):
            self._send(400, {"error": "'tenant' must be 1-63 letters, digits or "
                                      "underscores, starting with a letter or "
                                      "digit (it is a database name)"})
            return

        # AUTHENTICATE THE CLAIM BEFORE IT IS USED FOR ANYTHING (#373).
        # Ordering is the control: budget bucketing, breaker selection and audit
        # metadata all key off `tenant`, so a check that ran after any of them
        # would already have let a forged identity move real state.
        if not self.gateway.auth_master:
            self._send(503, {
                "error": "gateway_unauthenticated",
                "message": ("This gateway has no NC_AI_GATEWAY_KEY configured, "
                            "so it cannot verify which workspace is calling and "
                            "refuses to guess."),
            })
            return
        if not self.gateway.authenticated(
                tenant,
                self.headers.get(HEADER_TIMESTAMP, ""),
                raw_body,
                self.headers.get(HEADER_SIGNATURE, "")):
            # No detail about WHY. A caller learning "timestamp too old" versus
            # "bad signature" is being handed an oracle.
            self._send(401, {"error": "unauthenticated"})
            return
        self.gateway.reload()
        if auth_check:
            provider = self.gateway.provider
            self._send(200, {"authenticated": True, "provider": provider.name,
                             "model": getattr(provider, "_model", "") or "",
                             "real_provider": provider.name != "mock"})
            return

        if not auth_check and self.gateway.provider.name in EXTERNAL_PROVIDERS \
                and payload.get("external_ok") is not True:
            # The workspace says, inside the signed body, that the platform allowed its data to reach a third party.
            self._send(403, {"error": "ai_external_not_authorised",
                             "message": "This workspace is not allowed to use an external AI provider yet. "
                                        "Nothing was sent."})
            return

        try:
            if chatting:
                self._send(200, self.gateway.chat(tenant, payload, min(max(max_tokens, 1), 16_000), allowance))
            elif streaming:
                events = self.gateway.begin_stream(tenant, prompt, max_tokens, allowance)
                self._send_stream(tenant, events)
            else:
                self._send(200, self.gateway.complete(tenant, prompt, max_tokens, allowance))
        except BadChat as exc:
            self._send(400, {"error": "bad_chat", "message": str(exc)})
        except AllowanceExhausted:
            self._send(429, {"error": "ai_allowance_exhausted",
                             "message": "This workspace has used its monthly allowance for the AI assistant."})
        except BudgetExceeded as exc:
            # THE ACCEPTANCE CRITERION: "budget exhaustion returns a friendly
            # error". 429 with an explanation and a retry hint — never a 500,
            # which would read as a platform fault and invite a retry storm.
            self._send(429, {
                "error": "ai_budget_exhausted",
                "message": ("This workspace has used its AI allowance for now. "
                            "It refreshes automatically — try again later, or "
                            "contact your administrator to raise the limit."),
                "detail": str(exc),
                "usage": self.gateway.ledger.usage(tenant),
            })
        except RateLimited as exc:
            self._send(429, {
                "error": "ai_rate_limited",
                "message": ("Too many AI requests in a short time. "
                            "Please wait a moment and try again."),
                "detail": str(exc),
            })
        except CircuitOpen as exc:
            self._send(503, {
                "error": "ai_provider_unavailable",
                "message": ("The AI provider is temporarily unavailable. "
                            "Your data was not sent anywhere."),
                "detail": str(exc),
            })
        except ProviderError as exc:
            # str(exc) is a status code or a reason string by construction —
            # providers.py never puts a response body into the message.
            _log.warning(json.dumps({"event": "provider_error",
                                     "tenant": tenant, "detail": str(exc)}))
            self._send(502, {"error": "ai_provider_error",
                             "message": "The AI provider returned an error.",
                             "usage": {"cost_usd": getattr(exc, "cost_usd", 0.0)},
                             "detail": str(exc)})


def serve(host: str = "0.0.0.0", port: int = 8080) -> None:  # noqa: S104
    Handler.gateway = Gateway()
    _log.info(json.dumps({
        "event": "startup", "provider": Handler.gateway.provider.name,
        "port": port,
    }))
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    serve(port=int(os.environ.get("NC_AI_PORT", 8080)))
