#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for the AI gateway satellite (P5-T02 / #59).

Stdlib unittest, runnable directly — the satellite is not an Odoo module, so
Odoo's test runner never sees it. Same shape as scripts/ci/test_invariants.py.

    python3 satellites/ai_gateway/test_ai_gateway.py

Every clock is injected. Nothing here sleeps, and nothing here reaches the
network: a test suite that needs either would not run in CI, and a control that
is only exercised in production is not a control.
"""
import json
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import chat  # noqa: E402
import providers  # noqa: E402
from limits import (  # noqa: E402
    BudgetExceeded, BudgetLedger, CircuitBreaker, CircuitOpen, RateLimited,
    TenantLimits,
)
from providers import (  # noqa: E402
    MockProvider, ProviderError, build_provider,
)


class TestAbandonedStream(unittest.TestCase):

    def test_a_stream_closed_after_the_first_chunk_is_still_charged(self):
        from gateway import Gateway
        gateway = Gateway({"NC_AI_PROVIDER": "mock", "NC_AI_GATEWAY_KEY": "k"})
        self.assertEqual(gateway.ledger.usage("t1")["tokens_used"], 0)
        events = gateway.begin_stream("t1", "a reasonably long prompt " * 4, 256)
        next(events)            # what it may cost, then ...
        next(events)            # the first chunk is produced ...
        events.close()          # ... and the caller goes away
        self.assertGreater(gateway.ledger.usage("t1")["tokens_used"], 0)

    def test_a_completed_stream_is_charged_once_from_the_providers_count(self):
        from gateway import Gateway
        gateway = Gateway({"NC_AI_PROVIDER": "mock", "NC_AI_GATEWAY_KEY": "k"})
        events = list(gateway.begin_stream("t2", "hello there", 256))
        self.assertTrue(events[-1].get("done"))
        self.assertEqual(gateway.ledger.usage("t2")["tokens_used"], events[-1]["usage"]["total_tokens"])


class TestStreamingProviders(unittest.TestCase):

    def test_the_default_stream_is_one_chunk_then_a_completion(self):
        from providers import Completion, Provider

        class Plain(Provider):
            name = "plain"

            def complete(self, prompt, max_tokens):
                return Completion("whole answer", 3, 2, "plain", "m")

        items = list(Plain().stream("p", 10))
        self.assertEqual(items[0], "whole answer")
        self.assertIsInstance(items[-1], Completion)
        self.assertEqual(len(items), 2)

    def test_the_mock_streams_many_chunks_whose_join_is_the_final_text(self):
        from providers import Completion
        items = list(MockProvider().stream("a prompt", 256))
        chunks = [i for i in items if isinstance(i, str)]
        self.assertGreater(len(chunks), 3)
        self.assertEqual("".join(chunks), items[-1].text)
        self.assertIsInstance(items[-1], Completion)

    def test_the_anthropic_sse_parser_yields_text_then_usage(self):
        from providers import parse_anthropic_stream
        lines = [
            "event: message_start",
            'data: {"type":"message_start","message":{"model":"m1","usage":{"input_tokens":11}}}',
            "",
            'data: {"type":"ping"}',
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hel"}}',
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"lo"}}',
            'data: {"type":"message_delta","usage":{"output_tokens":5}}',
            'data: {"type":"message_stop"}',
        ]
        items = list(parse_anthropic_stream(lines))
        self.assertEqual(items[:2], ["Hel", "lo"])
        self.assertEqual(items[-1], {"usage": {"input_tokens": 11, "output_tokens": 5}, "model": "m1"})

    def test_an_error_frame_and_a_garbage_frame_are_provider_errors(self):
        from providers import parse_anthropic_stream
        with self.assertRaises(ProviderError):
            list(parse_anthropic_stream(['data: {"type":"error","error":{"type":"overloaded_error"}}']))
        with self.assertRaises(ProviderError):
            list(parse_anthropic_stream(["data: not json"]))


class FakeClock:
    """A clock the tests move by hand."""

    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestProviderSelection(unittest.TestCase):

    def test_defaults_to_mock_when_unset(self):
        """A misconfigured deployment must produce obviously-fake output rather
        than silently spending money or shipping tenant content somewhere."""
        self.assertIsInstance(build_provider({}), MockProvider)

    def test_anthropic_without_a_key_fails_at_construction(self):
        """Not mid-request: a gateway that starts without credentials and only
        finds out under load has turned a config error into an outage."""
        with self.assertRaises(ProviderError) as caught:
            build_provider({"NC_AI_PROVIDER": "anthropic", "NC_AI_API_KEY": ""})
        self.assertIn("NC_AI_API_KEY", str(caught.exception))

    def test_unknown_provider_is_refused_by_name(self):
        with self.assertRaises(ProviderError) as caught:
            build_provider({"NC_AI_PROVIDER": "definitely-not-a-provider"})
        self.assertIn("known: mock, anthropic", str(caught.exception))

    def test_mock_reports_honest_token_counts(self):
        """The mock must not report zero usage — budget accounting, rate
        limiting and the breaker are all exercised through it, and a stub that
        claims it consumed nothing would make those tests vacuous."""
        completion = MockProvider().complete("x" * 400, max_tokens=50)
        self.assertGreater(completion.input_tokens, 0)
        self.assertGreater(completion.output_tokens, 0)
        self.assertEqual(completion.total_tokens,
                         completion.input_tokens + completion.output_tokens)

    def test_mock_reaches_no_host(self):
        """Belt and braces: the default provider has no egress at all."""
        self.assertEqual(MockProvider().host, "")


class TestBudgetLedger(unittest.TestCase):

    def setUp(self):
        self.clock = FakeClock()
        self.ledger = BudgetLedger(
            TenantLimits(token_budget=1000, max_requests=3, window_seconds=60),
            clock=self.clock)

    def test_under_budget_is_allowed(self):
        self.ledger.check("t1", 100)  # must not raise

    def test_budget_exhaustion_raises_its_own_error(self):
        """THE ACCEPTANCE CRITERION: budget exhaustion must be distinguishable,
        so the gateway can answer 429-with-explanation instead of a 500."""
        self.ledger.record("t1", 950)
        with self.assertRaises(BudgetExceeded) as caught:
            self.ledger.check("t1", 100)
        self.assertIn("token budget exhausted", str(caught.exception))

    def test_the_check_happens_BEFORE_the_call(self):
        """A single oversized request must be refused up front. Charging only
        after success would let one call blow straight through the ceiling."""
        with self.assertRaises(BudgetExceeded):
            self.ledger.check("t1", 5000)

    def test_rate_limit_is_separate_from_budget(self):
        for _ in range(3):
            self.ledger.record("t1", 1)
        with self.assertRaises(RateLimited):
            self.ledger.check("t1", 1)

    def test_tenants_do_not_share_a_budget(self):
        """Cross-tenant bleed here would be a billing and fairness bug."""
        self.ledger.record("t1", 999)
        self.ledger.check("t2", 500)  # must not raise

    def test_window_resets_after_it_elapses(self):
        self.ledger.record("t1", 999)
        with self.assertRaises(BudgetExceeded):
            self.ledger.check("t1", 500)
        self.clock.advance(61)
        self.ledger.check("t1", 500)  # new window

    def test_usage_reports_metadata_only(self):
        self.ledger.record("t1", 42)
        usage = self.ledger.usage("t1")
        self.assertEqual(usage["tokens_used"], 42)
        # No key may carry content — §11 is metadata-only, never bodies.
        for key in usage:
            self.assertNotIn(key, ("prompt", "completion", "text", "body"))


class TestCircuitBreaker(unittest.TestCase):

    def setUp(self):
        self.clock = FakeClock()
        self.breaker = CircuitBreaker(
            failure_threshold=3, reset_seconds=30, clock=self.clock)

    def test_starts_closed(self):
        self.assertEqual(self.breaker.state, "closed")
        self.breaker.before_call()  # must not raise

    def test_opens_only_at_the_threshold(self):
        for _ in range(2):
            self.breaker.record_failure()
        self.assertEqual(self.breaker.state, "closed")
        self.breaker.record_failure()
        self.assertEqual(self.breaker.state, "open")

    def test_open_refuses_calls_with_an_actionable_message(self):
        for _ in range(3):
            self.breaker.record_failure()
        with self.assertRaises(CircuitOpen) as caught:
            self.breaker.before_call()
        self.assertIn("retrying in", str(caught.exception))

    def test_half_opens_after_the_reset_window(self):
        """Recovery must not require a restart."""
        for _ in range(3):
            self.breaker.record_failure()
        self.clock.advance(31)
        self.assertEqual(self.breaker.state, "half_open")
        self.breaker.before_call()  # a probe is allowed through

    def test_success_closes_it_again(self):
        for _ in range(3):
            self.breaker.record_failure()
        self.breaker.record_success()
        self.assertEqual(self.breaker.state, "closed")

    def test_a_success_resets_the_failure_run(self):
        """Consecutive failures, not cumulative — otherwise a long-lived
        gateway trips eventually no matter how healthy the provider is."""
        self.breaker.record_failure()
        self.breaker.record_failure()
        self.breaker.record_success()
        self.breaker.record_failure()
        self.breaker.record_failure()
        self.assertEqual(self.breaker.state, "closed")


class TestChat(unittest.TestCase):
    """Conversations with tools: the neutral shape, its translation, and the connection every adapter uses."""

    TOOLS = [{"name": "search_records", "description": "d", "input_schema": {"type": "object"}},
             {"name": "business_overview", "description": "d", "input_schema": {"type": "object"}}]
    TALK = [
        {"role": "user", "content": [{"type": "text", "text": "hi"},
                                     {"type": "image", "media_type": "image/png", "data": "QUJD"}]},
        {"role": "assistant", "content": [
            {"type": "opaque", "provider": "anthropic",
             "block": {"type": "thinking", "thinking": "", "signature": "s"}},
            {"type": "tool_use", "id": "t1", "name": "search_records", "input": {"model": "x"}}]},
        {"role": "user", "content": [{"type": "text", "text": "and"},
                                     {"type": "tool_result", "tool_use_id": "t1", "content": "[]", "is_error": True}]},
    ]

    def test_a_real_provider_can_open_a_connection(self):
        """`opener.open(context=...)` is a TypeError: every real provider call died on it before this helper."""
        import http.server
        import threading

        class Echo(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                size = int(self.headers["content-length"])
                body = self.rfile.read(size)
                if self.path == "/move":
                    self.send_response(302)
                    self.send_header("location", "/ok")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Echo)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = "http://127.0.0.1:%s" % server.server_port
            self.assertEqual(providers.post_json(base + "/ok", {}, {"a": 1}), {"a": 1})
            with self.assertRaises(providers.ProviderError):
                providers.post_json(base + "/move", {}, {"a": 1})
        finally:
            server.shutdown()
            server.server_close()

    def test_claude_gets_results_first_and_its_own_blocks_back(self):
        body = chat.to_anthropic("sys", self.TALK, self.TOOLS, "m", 100, False)
        self.assertEqual([b["type"] for b in body["messages"][2]["content"]], ["tool_result", "text"])
        self.assertEqual(body["messages"][1]["content"][0], self.TALK[1]["content"][0]["block"])
        self.assertEqual(body["messages"][0]["content"][1]["source"]["media_type"], "image/png")
        self.assertEqual(body["thinking"]["block_binding"], {"prefix_mismatch_behavior": "drop_block"})
        reply = chat.from_anthropic({"content": [{"type": "thinking", "thinking": "", "signature": "z"},
                                                 {"type": "tool_use", "id": "a", "name": "n", "input": {}}],
                                     "stop_reason": "tool_use", "usage": {"input_tokens": 3, "output_tokens": 4}}, "m")
        self.assertEqual((reply.stop_reason, reply.total_tokens, reply.content[0]["type"]), ("tools", 7, "opaque"))

    def test_claude_is_asked_with_the_header_its_thinking_field_needs(self):
        seen = {}

        def post(url, headers, payload, **kwargs):
            seen.update(headers)
            return {"content": [{"type": "text", "text": "ok"}]}

        with unittest.mock.patch.object(providers, "post_json", post):
            providers.AnthropicProvider("k", "m").chat("sys", self.TALK, self.TOOLS, 100)
        self.assertEqual(seen["anthropic-beta"], "thinking-binding-controls-2026-08-01")

    def test_openai_translation(self):
        body = chat.to_openai("sys", self.TALK, self.TOOLS, "m", 100, True)
        self.assertEqual([m["role"] for m in body["messages"]], ["system", "user", "assistant", "tool", "user"])
        self.assertEqual(json.loads(body["messages"][2]["tool_calls"][0]["function"]["arguments"]), {"model": "x"})
        self.assertNotIn("signature", json.dumps(body))
        reply = chat.from_openai({"choices": [{"finish_reason": "tool_calls", "message": {
            "content": None, "tool_calls": [{"id": "c", "type": "function", "function": {
                "name": "n", "arguments": "{\"a\": 1}"}}]}}]}, "m")
        self.assertEqual((reply.stop_reason, reply.content[0]["input"]), ("tools", {"a": 1}))

    def test_a_malformed_conversation_is_refused(self):
        for bad in ({"messages": []}, {"messages": [{"role": "system", "content": [{"type": "text", "text": "x"}]}]},
                    {"messages": [{"role": "user", "content": [{"type": "zip"}]}]},
                    {"messages": self.TALK, "tools": [{"name": "bad name", "description": "", "input_schema": {}}]}):
            with self.assertRaises(chat.BadChat):
                chat.check_chat(bad)
        self.assertTrue(chat.check_chat({"messages": self.TALK, "tools": self.TOOLS}))

    def test_the_demonstration_asks_for_figures_then_answers(self):
        provider = providers.build_provider({})
        first = provider.chat("", [{"role": "user", "content": [{"type": "text", "text": "how are we"}]}],
                              self.TOOLS, 50)
        self.assertEqual((first.stop_reason, first.content[0]["name"]), ("tools", "business_overview"))
        call = provider.chat("", [{"role": "user", "content": [
            {"type": "text", "text": '/tool search_records {"model": "a"}'}]}], self.TOOLS, 50)
        self.assertEqual(call.content[0]["input"], {"model": "a"})
        last = provider.chat("Answer in Arabic", [{"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "x", "content": "{}"}]}], self.TOOLS, 50)
        self.assertEqual((last.stop_reason, last.content[0]["type"]), ("end", "text"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
