#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""The cost of a call, the monthly allowance and the key file. No network: the provider is a stand-in.

    python3 satellites/ai_gateway/test_allowance.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import credentials  # noqa: E402
from chat import ChatReply  # noqa: E402
from gateway import AllowanceExhausted, Gateway, Handler  # noqa: E402
from pricing import Pricing, UnknownPrice  # noqa: E402
from providers import Completion, ProviderError  # noqa: E402
from test_gateway_http import TEST_MASTER, GatewayServerCase, TestChatEndpoint, _post, _post_stream  # noqa: E402

HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-6"
REAL = {"NC_AI_PROVIDER": "anthropic", "NC_AI_API_KEY": "not-a-key", "NC_AI_MODEL": SONNET,
        "NC_AI_GATEWAY_KEY": TEST_MASTER, "NC_AI_CREDENTIALS_FILE": "/nonexistent/provider.json"}


class TestPricing(unittest.TestCase):

    def test_the_cost_is_the_published_price(self):
        pricing = Pricing([HAIKU, SONNET], {})
        self.assertEqual(pricing.cost(SONNET, 1_000_000, 100_000), 3.0)
        self.assertEqual(pricing.cost(HAIKU, 100_000, 1_000), 0.0105)
        self.assertEqual(pricing.cost(HAIKU, 200_000, 1_000), 0.1025, "a long prompt has its own price")

    def test_a_model_without_a_price_is_refused_unless_one_is_configured(self):
        for given in ({}, {"NC_AI_PRICE_INPUT": "1"}, {"NC_AI_PRICE_INPUT": "0", "NC_AI_PRICE_OUTPUT": "1"}):
            with self.assertRaises(UnknownPrice):
                Pricing(["claude-next"], given)
        with self.assertRaises(UnknownPrice):
            Gateway(dict(REAL, NC_AI_MODEL="claude-next"))
        with self.assertRaises(UnknownPrice):
            Gateway(dict(REAL, NC_AI_MODEL_DEEP="claude-next"))
        self.assertEqual(Pricing(["claude-next"], {"NC_AI_PRICE_INPUT": "1", "NC_AI_PRICE_OUTPUT": "2"})
                         .cost("claude-next", 1_000_000, 1_000_000), 3.0)


class TestAllowance(GatewayServerCase):
    ENV = REAL

    def setUp(self):
        super().setUp()
        self.calls = []
        provider = Handler.gateway.provider

        def chat(system, messages, tools, max_tokens, deep=False):
            self.calls.append("chat")
            return ChatReply([{"type": "text", "text": "ok"}], "end", 1000, 100, "anthropic", SONNET + "-dated")

        def complete(prompt, max_tokens):
            self.calls.append("complete")
            return Completion("ok", 1000, 100, "anthropic", SONNET + "-dated")

        def stream(prompt, max_tokens):
            self.calls.append("stream")
            yield "ok"
            yield Completion("ok", 1000, 100, "anthropic", SONNET + "-dated")
        provider.chat, provider.complete, provider.stream = chat, complete, stream

    def _payload(self, **extra):
        return dict(TestChatEndpoint.TALK, prompt="hello", external_ok=True, max_tokens=1000, **extra)

    def test_every_answer_says_what_it_cost(self):
        for path in ("chat", "complete"):
            status, body = _post(f"{self.base}/v1/{path}", self._payload(allowance_usd=1))
            self.assertEqual((status, body["usage"]["cost_usd"]), (200, 0.003))
        status, _, events = _post_stream(f"{self.base}/v1/stream", self._payload(allowance_usd=1))
        self.assertEqual((status, events[-1]["usage"]["cost_usd"]), (200, 0.003))
        self.assertGreaterEqual(events[0]["reserve_usd"], 0.01, "1000 tokens of answer at 10 dollars a million")

    def test_nothing_is_sent_when_what_is_left_may_not_cover_it(self):
        for left in ({}, {"allowance_usd": 0}, {"allowance_usd": None}, {"allowance_usd": 0.009}):
            for path in ("chat", "complete", "stream"):
                status, body = _post(f"{self.base}/v1/{path}", self._payload(**left))
                self.assertEqual((status, body["error"]), (429, "ai_allowance_exhausted"), (path, left))
        self.assertEqual(self.calls, [])

    def test_an_allowance_that_is_not_a_figure_is_refused(self):
        for bad in (-1, "x", float("nan"), float("inf"), [1]):
            self.assertEqual(_post(f"{self.base}/v1/chat", self._payload(allowance_usd=bad))[0], 400, bad)
        self.assertEqual(self.calls, [])

    def test_a_failure_costs_only_what_may_be_on_the_bill(self):
        for text, billed in (("provider returned HTTP 529", False), ("provider unreachable: gaierror", False),
                             ("provider exceeded the 90s total deadline", True),
                             ("provider unreachable: TimeoutError", True)):
            def fail(*args, _text=text):
                raise ProviderError(_text)
            Handler.gateway.provider.chat = fail
            status, body = _post(f"{self.base}/v1/chat", self._payload(allowance_usd=1))
            self.assertEqual((status, body["usage"]["cost_usd"] > 0), (502, billed), text)

    def test_the_demonstration_needs_no_allowance(self):
        Handler.gateway = Gateway({"NC_AI_PROVIDER": "mock", "NC_AI_GATEWAY_KEY": TEST_MASTER})
        status, body = _post(f"{self.base}/v1/complete", {"tenant": "t1", "prompt": "hello"})
        self.assertEqual((status, body["usage"]["cost_usd"]), (200, 0))


class TestKeyFile(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "provider.json")
        self.env = {"NC_AI_GATEWAY_KEY": "k", "NC_AI_CREDENTIALS_FILE": self.path}

    def test_a_key_is_taken_up_replaced_and_removed_without_a_restart(self):
        gateway = Gateway(self.env)
        self.assertEqual(gateway.provider.name, "mock")
        credentials.store(self.path, "anthropic", HAIKU, "sk-ant-first")
        gateway.reload()
        self.assertEqual((gateway.provider.name, gateway.provider._model, gateway.provider._api_key),
                         ("anthropic", HAIKU, "sk-ant-first"))
        with self.assertRaises(AllowanceExhausted):
            gateway.reserve(gateway.active, 0.0, 1, 100)
        credentials.store(self.path, "anthropic", SONNET, "sk-ant-second", deep="claude-opus-5-6")
        gateway.reload()
        self.assertEqual((gateway.provider._model, gateway.provider.deep_model, gateway.provider._api_key),
                         (SONNET, "claude-opus-5-6", "sk-ant-second"))
        os.remove(self.path)
        gateway.reload()
        self.assertEqual(gateway.provider.name, "mock")

    def test_an_unusable_file_changes_nothing_and_is_not_quoted(self):
        credentials.store(self.path, "anthropic", HAIKU, "sk-ant-first")
        gateway = Gateway(self.env)
        for content in ('{"key": "sk-ant-secret"', "[]", '{"key": "sk-ant-secret"}',
                        json.dumps({"provider": "anthropic", "model": "claude-next", "key": "sk-ant-secret"})):
            Path(self.path).write_text(content, encoding="utf-8")
            with self.assertLogs("ai_gateway", "ERROR") as logs:
                gateway.reload()
            self.assertNotIn("sk-ant", "".join(logs.output))
            self.assertEqual(gateway.provider._api_key, "sk-ant-first")

    def test_only_its_owner_can_read_it(self):
        credentials.store(self.path, "anthropic", HAIKU, "sk-ant-first")
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def _enter(self, *args, key="sk-ant-" + "x" * 40, problem=""):
        asked, said = [], io.StringIO()

        def ask(given, model):
            asked.append((given, model))
            return problem
        old = os.environ.get("NC_AI_CREDENTIALS_FILE")
        os.environ["NC_AI_CREDENTIALS_FILE"] = self.path
        try:
            with contextlib.redirect_stdout(said):
                code = credentials.main(list(args), ask=ask, source=io.StringIO(key + "\r\n"))
        finally:
            os.environ.pop("NC_AI_CREDENTIALS_FILE")
            if old is not None:
                os.environ["NC_AI_CREDENTIALS_FILE"] = old
        self.assertNotIn("sk-ant", said.getvalue(), "the key is never shown")
        return code, asked

    def test_a_key_is_stored_only_after_the_provider_accepted_it(self):
        self.assertEqual(self._enter("--model", HAIKU, problem="the key was refused")[0], 1)
        self.assertEqual(self._enter("--model", "claude-next")[0], 1)
        self.assertEqual(self._enter(key="sk-proj-somethingelse-entirely")[0], 1)
        self.assertEqual(self._enter(key="")[0], 1)
        self.assertFalse(os.path.exists(self.path))
        code, asked = self._enter("--model", SONNET, "--deep", "claude-opus-5-6")
        self.assertEqual((code, [model for _key, model in asked]), (0, [SONNET, "claude-opus-5-6"]))
        self.assertEqual(Gateway(self.env).provider._api_key, "sk-ant-" + "x" * 40)
        self.assertEqual(self._enter("--remove")[0], 0)
        self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
