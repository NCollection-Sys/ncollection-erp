#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTTP-layer tests for the AI gateway satellite (P5-T02 / #59).

Binds a real server on an ephemeral port and drives it over real HTTP — the
routing, status codes and error mapping are the point, and a test that called
`Gateway.complete()` directly would prove none of them.

Still no network egress: the provider is `mock`, which reaches nothing.

    python3 satellites/ai_gateway/test_gateway_http.py
"""
import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gateway import Gateway, Handler  # noqa: E402
from tenant_auth import HEADER_SIGNATURE, HEADER_TIMESTAMP, sign  # noqa: E402


# The dev master these tests authenticate with. Not a secret: it never leaves
# this file and the gateway under test is ephemeral.
TEST_MASTER = "test-master-key-for-unit-tests-only"


def _post(url: str, payload: dict, master: str | None = TEST_MASTER,
          tenant: str | None = None, skew: float = 0.0) -> tuple[int, dict]:
    """POST JSON, returning (status, body) for success AND error responses.

    Signs the request by default (#373). `master`/`tenant`/`skew` exist so a
    test can deliberately sign with the WRONG key, forge a different tenant, or
    backdate the timestamp — the three ways this must fail.
    """
    body = json.dumps(payload).encode("utf-8")
    headers = {"content-type": "application/json"}
    if master:
        claimed = tenant if tenant is not None else str(payload.get("tenant", ""))
        stamp = "%d" % int(time.time() + skew)
        headers[HEADER_TIMESTAMP] = stamp
        headers[HEADER_SIGNATURE] = sign(master, claimed, stamp, body)
    request = urllib.request.Request(
        url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class GatewayServerCase(unittest.TestCase):
    """Base: a live gateway on an ephemeral port, with configurable env."""

    ENV: dict = {"NC_AI_PROVIDER": "mock",
                 "NC_AI_GATEWAY_KEY": TEST_MASTER}

    def setUp(self):
        Handler.gateway = Gateway(dict(self.ENV))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def url_complete(self):
        return f"{self.base}/v1/complete"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()


class TestHealthAndRouting(GatewayServerCase):

    def test_healthz_reports_provider_and_circuit(self):
        """The satellite contract (§10) requires a health endpoint; it must say
        something useful, not merely 200."""
        status, body = _get(f"{self.base}/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["provider"], "mock")
        self.assertEqual(body["circuits_open"], 0)
        self.assertTrue(body["authenticated"])

    def test_unknown_paths_are_404(self):
        self.assertEqual(_get(f"{self.base}/")[0], 404)
        self.assertEqual(_post(f"{self.base}/v1/anything", {"a": 1})[0], 404)


class TestCompletion(GatewayServerCase):

    def test_a_completion_returns_text_and_usage(self):
        status, body = _post(f"{self.base}/v1/complete",
                             {"tenant": "t1", "prompt": "hello there"})
        self.assertEqual(status, 200)
        self.assertIn("text", body)
        self.assertGreater(body["usage"]["total_tokens"], 0)
        self.assertEqual(body["provider"], "mock")

    def test_missing_fields_are_refused_without_echoing_the_body(self):
        """The request body is tenant content; a 400 must not reflect it back."""
        status, body = _post(f"{self.base}/v1/complete", {"prompt": "no tenant"})
        self.assertEqual(status, 400)
        self.assertNotIn("no tenant", json.dumps(body))

    def test_empty_prompt_is_refused(self):
        status, _ = _post(f"{self.base}/v1/complete", {"tenant": "t1", "prompt": ""})
        self.assertEqual(status, 400)


class TestBudgetExhaustion(GatewayServerCase):
    """THE ACCEPTANCE CRITERION: 'budget exhaustion returns a friendly error'."""

    ENV = {"NC_AI_PROVIDER": "mock", "NC_AI_GATEWAY_KEY": TEST_MASTER,
           "NC_AI_TOKEN_BUDGET": "50",
           "NC_AI_MAX_REQUESTS": "100"}

    def test_exhaustion_is_429_not_500(self):
        """A 500 would read as a platform fault and invite a retry storm."""
        _post(f"{self.base}/v1/complete",
              {"tenant": "t1", "prompt": "x" * 400, "max_tokens": 40})
        status, body = _post(f"{self.base}/v1/complete",
                             {"tenant": "t1", "prompt": "x" * 400, "max_tokens": 40})
        self.assertEqual(status, 429)
        self.assertEqual(body["error"], "ai_budget_exhausted")

    def test_the_message_is_friendly_and_actionable(self):
        """'Friendly' means a human can act on it: what happened, and what to do."""
        _post(f"{self.base}/v1/complete",
              {"tenant": "t1", "prompt": "x" * 400, "max_tokens": 40})
        _, body = _post(f"{self.base}/v1/complete",
                        {"tenant": "t1", "prompt": "x" * 400, "max_tokens": 40})
        message = body["message"]
        self.assertIn("allowance", message)
        self.assertIn("try again later", message)
        self.assertNotIn("Traceback", message)
        # And it tells the caller where they stand.
        self.assertIn("tokens_used", body["usage"])

    def test_one_tenant_cannot_exhaust_another(self):
        for _ in range(3):
            _post(f"{self.base}/v1/complete",
                  {"tenant": "t1", "prompt": "x" * 400, "max_tokens": 40})
        status, _ = _post(f"{self.base}/v1/complete",
                          {"tenant": "t2", "prompt": "hi", "max_tokens": 5})
        self.assertEqual(status, 200)


class TestRateLimit(GatewayServerCase):

    ENV = {"NC_AI_PROVIDER": "mock", "NC_AI_GATEWAY_KEY": TEST_MASTER,
           "NC_AI_MAX_REQUESTS": "2",
           "NC_AI_TOKEN_BUDGET": "1000000"}

    def test_rate_limit_is_a_distinct_friendly_error(self):
        for _ in range(2):
            _post(f"{self.base}/v1/complete", {"tenant": "t1", "prompt": "hi"})
        status, body = _post(f"{self.base}/v1/complete",
                             {"tenant": "t1", "prompt": "hi"})
        self.assertEqual(status, 429)
        self.assertEqual(body["error"], "ai_rate_limited")
        self.assertIn("wait a moment", body["message"])


class TestTenantAuthentication(GatewayServerCase):
    """#373 — the tenant claim must be PROVEN, not believed.

    Before this, `gateway.py` did `tenant = str(payload["tenant"])` and trusted
    it, so anything able to reach the port could spend another workspace's AI
    allowance and misattribute its audit metadata. The old proof script
    DEMONSTRATED the hole rather than catching it: it sent self-declared
    tenants and had them accepted.
    """

    def test_an_unsigned_request_is_refused(self):
        status, body = _post(f"{self.base}/v1/complete",
                             {"tenant": "acme", "prompt": "hi"}, master=None)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"], "unauthenticated")

    def test_a_signature_from_the_wrong_master_is_refused(self):
        status, _ = _post(f"{self.base}/v1/complete",
                          {"tenant": "acme", "prompt": "hi"},
                          master="not-the-real-master")
        self.assertEqual(status, 401)

    def test_a_tenant_cannot_sign_as_a_DIFFERENT_tenant(self):
        """THE ACTUAL VULNERABILITY. Holding acme's key must not let you spend
        globex's budget — which is why the key is derived per tenant rather
        than shared."""
        from tenant_auth import derive_tenant_key
        self.assertNotEqual(derive_tenant_key(TEST_MASTER, "acme"),
                            derive_tenant_key(TEST_MASTER, "globex"))
        # Sign for "acme" but claim to be "globex" in the body.
        status, _ = _post(f"{self.base}/v1/complete",
                          {"tenant": "globex", "prompt": "hi"}, tenant="acme")
        self.assertEqual(status, 401)

    def test_a_stale_signature_is_refused(self):
        """Replay protection. The timestamp is inside the signed material, so a
        captured request cannot be replayed once the window closes."""
        status, _ = _post(f"{self.base}/v1/complete",
                          {"tenant": "acme", "prompt": "hi"}, skew=-3600)
        self.assertEqual(status, 401)

    def test_a_tampered_body_is_refused(self):
        """The signature covers the body, so an intermediary cannot enlarge
        max_tokens or swap the prompt after signing."""
        import urllib.request as _r
        body = json.dumps({"tenant": "acme", "prompt": "hi"}).encode()
        stamp = "%d" % int(time.time())
        sig = sign(TEST_MASTER, "acme", stamp, body)
        tampered = json.dumps({"tenant": "acme", "prompt": "GIVE ME EVERYTHING"}).encode()
        req = _r.Request(f"{self.base}/v1/complete", data=tampered, method="POST",
                         headers={"content-type": "application/json",
                                  HEADER_TIMESTAMP: stamp,
                                  HEADER_SIGNATURE: sig})
        try:
            with _r.urlopen(req, timeout=10) as resp:
                status = resp.status
        except urllib.error.HTTPError as exc:
            status = exc.code
        self.assertEqual(status, 401)

    def test_a_properly_signed_request_still_works(self):
        """The other half. A control that refuses everything passes every
        negative test and ships an outage."""
        status, body = _post(f"{self.base}/v1/complete",
                             {"tenant": "acme", "prompt": "hi"})
        self.assertEqual(status, 200)
        self.assertIn("text", body)


class TestTenantAndTimestampValidation(GatewayServerCase):
    """Round-2 review findings, pinned.

    Both are the same lesson: a check is only worth what its EDGES are worth,
    and neither of these had a test at all when it shipped.
    """

    def test_a_tenant_with_a_trailing_newline_is_refused(self):
        """`$` matches before a trailing newline, so `match()` accepted
        "acme\n" — from a stock JSON escape, no exotic bytes. Third instance of
        this anchor bug in one week (the PII filter shipped it twice)."""
        for bad in ("acme\n", "acme\r", "\n", "ac me", "-acme", "acme.1", "_acme",
                    "acme_\n", "acmé", "a/../b", "a;b", "a'b", "a" * 64, ""):
            status, _ = _post(self.url_complete(),
                              {"tenant": bad, "prompt": "hi"}, tenant=bad)
            self.assertIn(status, (400, 401), "tenant %r must not be accepted" % bad)

    def test_a_real_database_name_is_still_accepted(self):
        """The other half — the platform's own fixtures must still work."""
        for good in ("acme", "rtclienta", "e2eadmin", "cronscopeplatform",
                     "ncollection_demo", "a_b_c", "platform-db", "a" * 63):
            status, _ = _post(self.url_complete(),
                              {"tenant": good, "prompt": "hi"})
            self.assertEqual(status, 200, good)

    def test_underscore_names_cannot_impersonate_each_other_or_share_a_budget(self):
        """Widening the charset must not let one tenant act as another: the key is derived from the exact string."""
        from tenant_auth import derive_tenant_key
        names = ("ncollection", "ncollection_demo", "ncollection_demo_", "ncollection__demo", "ncollectiondemo")
        keys = {derive_tenant_key(TEST_MASTER, n) for n in names}
        self.assertEqual(len(keys), len(names), "every distinct name has its own key")
        for signer in names:
            for claimed in names:
                if signer == claimed:
                    continue
                status, _ = _post(self.url_complete(), {"tenant": claimed, "prompt": "hi"}, tenant=signer)
                self.assertEqual(status, 401, "%s must not act as %s" % (signer, claimed))
        status, _ = _post(self.url_complete(), {"tenant": "ncollection_demo", "prompt": "hi"})
        self.assertEqual(status, 200)

    def test_an_underscore_tenant_is_refused_without_a_signature(self):
        status, _ = _post(self.url_complete(), {"tenant": "ncollection_demo", "prompt": "hi"}, master=None)
        self.assertEqual(status, 401)

    def test_a_nan_timestamp_cannot_make_a_signature_immortal(self):
        """float('nan') parses, and every comparison with NaN is False, so the
        freshness window was skipped entirely — a signature that never expires.
        Parsed with int() now; this test is why it stays that way."""
        for bad_stamp in ("nan", "NaN", "inf", "-inf", "1e10", "0x10", "3.5"):
            body = json.dumps({"tenant": "acme", "prompt": "hi"}).encode()
            sig = sign(TEST_MASTER, "acme", bad_stamp, body)
            req = urllib.request.Request(
                self.url_complete(), data=body, method="POST",
                headers={"content-type": "application/json",
                         HEADER_TIMESTAMP: bad_stamp, HEADER_SIGNATURE: sig})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    status = resp.status
            except urllib.error.HTTPError as exc:
                status = exc.code
            self.assertEqual(status, 401, "timestamp %r" % bad_stamp)


class TestUnconfiguredGatewayFailsClosed(GatewayServerCase):
    """No master configured => refuse, do not run open.

    Running unauthenticated with a warning in the log is exactly how #373
    existed. A log line is not a control.
    """

    ENV = {"NC_AI_PROVIDER": "mock"}   # deliberately no NC_AI_GATEWAY_KEY

    def test_requests_are_refused_with_an_actionable_message(self):
        status, body = _post(f"{self.base}/v1/complete",
                             {"tenant": "acme", "prompt": "hi"})
        self.assertEqual(status, 503)
        self.assertEqual(body["error"], "gateway_unauthenticated")
        self.assertIn("NC_AI_GATEWAY_KEY", body["message"])

    def test_healthz_says_it_is_unauthenticated(self):
        """Operators need to see this without sending a request."""
        _, body = _get(f"{self.base}/healthz")
        self.assertFalse(body["authenticated"])


class TestOversizedRequest(GatewayServerCase):

    def test_a_huge_body_is_refused_before_it_is_read(self):
        """A prompt is text; anything this large is a bug or an attack."""
        status, _ = _post(f"{self.base}/v1/complete",
                          {"tenant": "t1", "prompt": "x" * (300 * 1024)})
        self.assertEqual(status, 413)


def _post_stream(url: str, payload: dict, master: str | None = TEST_MASTER):
    """POST to the stream endpoint; returns (status, content_type, events)."""
    body = json.dumps(payload).encode("utf-8")
    headers = {"content-type": "application/json"}
    if master:
        stamp = "%d" % int(time.time())
        headers[HEADER_TIMESTAMP] = stamp
        headers[HEADER_SIGNATURE] = sign(master, str(payload.get("tenant", "")), stamp, body)
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            events = [json.loads(line) for line in response.read().decode("utf-8").splitlines() if line]
            return response.status, response.headers.get("content-type"), events
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("content-type"), [json.loads(exc.read().decode("utf-8"))]


class TestStreaming(GatewayServerCase):
    """P5-T06 streaming: the same admission as /v1/complete, then NDJSON."""

    def test_a_stream_is_several_deltas_then_one_done_with_usage(self):
        status, ctype, events = _post_stream(f"{self.base}/v1/stream",
                                             {"tenant": "t1", "prompt": "hello there"})
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "application/x-ndjson")
        deltas = [e["delta"] for e in events if "delta" in e]
        self.assertGreater(len(deltas), 3, "the mock must really stream, not send one chunk")
        self.assertTrue(events[-1].get("done"))
        self.assertEqual(events[-1]["provider"], "mock")
        self.assertGreater(events[-1]["usage"]["total_tokens"], 0)
        self.assertEqual([e for e in events[:-1] if "delta" not in e], [{"start": True, "reserve_usd": 0.0}])
        self.assertEqual(events[-1]["usage"]["cost_usd"], 0, "the demonstration costs nothing")

    def test_the_stream_is_authenticated_exactly_like_complete(self):
        status, _, _ = _post_stream(f"{self.base}/v1/stream",
                                    {"tenant": "t1", "prompt": "x"}, master=None)
        self.assertEqual(status, 401)
        status, _, _ = _post_stream(f"{self.base}/v1/stream",
                                    {"tenant": "t1", "prompt": "x"}, master="wrong-master")
        self.assertEqual(status, 401)

    def test_streamed_usage_is_charged_to_the_budget(self):
        _post_stream(f"{self.base}/v1/stream", {"tenant": "t1", "prompt": "hello there"})
        used = Handler.gateway.ledger.usage("t1")
        self.assertTrue(used, "a finished stream must be recorded against the tenant")


class TestStreamingAdmission(GatewayServerCase):
    """A refused stream is an ordinary status code, never a 200 that dies."""

    ENV = {"NC_AI_PROVIDER": "mock", "NC_AI_GATEWAY_KEY": TEST_MASTER,
           "NC_AI_TOKEN_BUDGET": "50", "NC_AI_MAX_REQUESTS": "100"}

    def test_an_exhausted_budget_is_429_before_any_stream_starts(self):
        status, ctype, events = _post_stream(f"{self.base}/v1/stream",
                                             {"tenant": "t1", "prompt": "x" * 400})
        self.assertEqual(status, 429)
        self.assertEqual(ctype, "application/json")
        self.assertEqual(events[0]["error"], "ai_budget_exhausted")


class TestAuthCheck(GatewayServerCase):
    """The readiness probe: identity accepted and provider named, the provider never called."""

    def test_signed_probe_is_accepted_and_spends_nothing(self):
        before = Handler.gateway.ledger.usage("t1")
        status, body = _post(f"{self.base}/v1/auth-check", {"tenant": "t1"})
        self.assertEqual(status, 200)
        self.assertEqual((body["authenticated"], body["provider"], body["real_provider"]), (True, "mock", False))
        self.assertEqual(Handler.gateway.ledger.usage("t1"), before, "no tokens spent")

    def test_wrong_key_or_forged_tenant_is_refused(self):
        self.assertEqual(_post(f"{self.base}/v1/auth-check", {"tenant": "t1"}, master="wrong")[0], 401)
        self.assertEqual(_post(f"{self.base}/v1/auth-check", {"tenant": "t1"}, tenant="t2")[0], 401)
        self.assertEqual(_post(f"{self.base}/v1/auth-check", {"tenant": "t1"}, master=None)[0], 401)


class TestChatEndpoint(GatewayServerCase):

    TALK = {"tenant": "t1",
            "messages": [{"role": "user", "content": [{"type": "text", "text": "/tool open_view {}"}]}],
            "tools": [{"name": "open_view", "description": "d", "input_schema": {"type": "object"}}]}

    def test_a_turn_is_answered_and_charged(self):
        status, body = _post(f"{self.base}/v1/chat", self.TALK)
        self.assertEqual((status, body["stop_reason"], body["content"][0]["name"]), (200, "tools", "open_view"))
        self.assertGreater(Handler.gateway.ledger.usage("t1")["tokens_used"], 0)

    def test_it_is_signed_like_every_other_call(self):
        self.assertEqual(_post(f"{self.base}/v1/chat", self.TALK, master="wrong")[0], 401)
        self.assertEqual(_post(f"{self.base}/v1/chat", self.TALK, tenant="t2")[0], 401)

    def test_a_malformed_conversation_is_400(self):
        self.assertEqual(_post(f"{self.base}/v1/chat", {"tenant": "t1", "messages": "x"})[0], 400)


class TestExternalProviderNeedsPermission(GatewayServerCase):
    """A real provider is a third party: without the workspace's signed permission nothing leaves, on any endpoint."""

    ENV = {"NC_AI_PROVIDER": "anthropic", "NC_AI_API_KEY": "not-a-key", "NC_AI_GATEWAY_KEY": TEST_MASTER}

    def test_nothing_is_sent_without_it(self):
        def never(*args, **kwargs):
            raise AssertionError("the provider was called")
        provider = Handler.gateway.provider
        provider.chat = provider.complete = provider.stream = never
        for path in ("chat", "complete", "stream"):
            for claim in (None, "true", 1):
                payload = dict(TestChatEndpoint.TALK, prompt="hello", external_ok=claim)
                status, body = _post(f"{self.base}/v1/{path}", payload)
                self.assertEqual((status, body["error"]), (403, "ai_external_not_authorised"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
