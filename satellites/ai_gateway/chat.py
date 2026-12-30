# -*- coding: utf-8 -*-
"""Conversations with tools: one neutral shape, translated per provider.

The gateway never runs a tool. The workspace sends the conversation and the list of tools; the provider answers with
text and/or tool calls; the workspace runs the calls as the signed-in user and sends the results in the next request.

Neutral content blocks (the workspace knows only these):
    {"type": "text", "text": str}
    {"type": "image", "media_type": "image/png", "data": base64}
    {"type": "tool_use", "id": str, "name": str, "input": dict}
    {"type": "tool_result", "tool_use_id": str, "content": str, "is_error": bool}
    {"type": "document", "media_type": "application/pdf", "name": str, "data": base64}
    {"type": "opaque", "provider": str, "block": dict}
        a provider's own block (Claude's thinking) that has to come back unchanged; dropped for any other provider
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

MAX_MESSAGES = 200
MAX_TOOLS = 40
_NAME_RE = re.compile(r"[a-zA-Z0-9_-]{1,64}")
_IMAGE_TYPES = ("image/png", "image/jpeg", "image/webp", "image/gif")


class BadChat(ValueError):
    """The request is not a conversation. The text never quotes what was sent."""


@dataclass
class ChatReply:
    content: list = field(default_factory=list)
    stop_reason: str = "end"            # end | tools | length | refused
    input_tokens: int = 0
    output_tokens: int = 0
    provider: str = ""
    model: str = ""

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


def check_chat(payload: dict) -> tuple[str, list, list]:
    """(system, messages, tools), or BadChat."""
    system, messages, tools = payload.get("system") or "", payload.get("messages"), payload.get("tools") or []
    if not isinstance(system, str) or not isinstance(messages, list) or not isinstance(tools, list):
        raise BadChat("'messages' and 'tools' must be lists")
    if not 1 <= len(messages) <= MAX_MESSAGES or len(tools) > MAX_TOOLS:
        raise BadChat("too many messages or tools")
    for message in messages:
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant") \
                or not isinstance(message.get("content"), list) or not message["content"]:
            raise BadChat("every message needs a role and a content list")
        for block in message["content"]:
            if not isinstance(block, dict):
                raise BadChat("a content block must be an object")
            kind = block.get("type")
            ok = (kind == "text" and isinstance(block.get("text"), str)
                  or kind == "image" and block.get("media_type") in _IMAGE_TYPES and isinstance(block.get("data"), str)
                  or kind == "document" and block.get("media_type") == "application/pdf"
                  and isinstance(block.get("data"), str)
                  or kind == "tool_use" and isinstance(block.get("input"), dict) and isinstance(block.get("id"), str)
                  and _NAME_RE.fullmatch(str(block.get("name")))
                  or kind == "tool_result" and isinstance(block.get("tool_use_id"), str)
                  and isinstance(block.get("content"), str)
                  or kind == "opaque" and isinstance(block.get("block"), dict))
            if not ok:
                raise BadChat("unknown or incomplete content block")
    for tool in tools:
        if not isinstance(tool, dict) or not _NAME_RE.fullmatch(str(tool.get("name"))) \
                or not isinstance(tool.get("description"), str) or not isinstance(tool.get("input_schema"), dict):
            raise BadChat("every tool needs a name, a description and an input_schema")
    return system, messages, tools


def estimate_tokens(system: str, messages: list, tools: list) -> int:
    """~4 characters a token, plus the files."""
    files = [b for m in messages for b in m["content"] if b.get("type") in ("image", "document")]
    chars = (len(system) + len(json.dumps(messages, ensure_ascii=False)) + len(json.dumps(tools))
             - sum(len(b["data"]) for b in files))
    # A picture is charged a flat 1500, a PDF by its size (about 100 KB a page at 2000 tokens), never as base64 text.
    return max(1, chars // 4) + sum(1500 if b["type"] == "image" else 2000 + len(b["data"]) // 65 for b in files)


# ------------------------------------------------------------------ Claude, Messages API
def to_anthropic(system, messages, tools, model, max_tokens, deep):
    out = []
    for message in messages:
        content = []
        for block in message["content"]:
            kind = block["type"]
            if kind == "opaque":
                if block.get("provider") == "anthropic":
                    content.append(block["block"])
            elif kind == "image":
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": block["media_type"], "data": block["data"]}})
            elif kind == "document":
                content.append({"type": "document", "source": {
                    "type": "base64", "media_type": block["media_type"], "data": block["data"]}})
            elif kind == "tool_result":
                content.append({"type": "tool_result", "tool_use_id": block["tool_use_id"],
                                "content": block["content"], "is_error": bool(block.get("is_error"))})
            elif kind == "tool_use":
                content.append({k: block[k] for k in ("type", "id", "name", "input")})
            elif block["text"].strip():
                content.append({"type": "text", "text": block["text"]})
        # Results first: text before a tool_result is refused by the API.
        content.sort(key=lambda b: b["type"] != "tool_result" if message["role"] == "user" else 0)
        if content:
            out.append({"role": message["role"], "content": content})
    body = {"model": model, "max_tokens": max_tokens, "messages": out,
            "output_config": {"effort": "high" if deep else "low"},
            # Hiding a name that a later search revealed edits an earlier message on purpose. Claude ties its thinking
            # to the exact history: drop that thinking then, instead of refusing the question (400).
            "thinking": {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}}
    if system:
        body["system"] = system
    if tools:
        body["tools"] = [{k: t[k] for k in ("name", "description", "input_schema")} for t in tools]
    return body


def from_anthropic(payload, model) -> ChatReply:
    content = []
    for block in payload["content"]:
        kind = block["type"]
        if kind == "text":
            content.append({"type": "text", "text": block["text"]})
        elif kind == "tool_use":
            content.append({"type": "tool_use", "id": block["id"], "name": block["name"],
                            "input": block["input"] or {}})
        else:
            content.append({"type": "opaque", "provider": "anthropic", "block": block})
    usage = payload.get("usage") or {}
    stop = {"tool_use": "tools", "max_tokens": "length", "model_context_window_exceeded": "length",
            "refusal": "refused"}.get(payload.get("stop_reason"), "end")
    return ChatReply(content, stop, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0)),
                     "anthropic", payload.get("model") or model)


# ------------------------------------------------------------------ OpenAI, Chat Completions
def to_openai(system, messages, tools, model, max_tokens, deep):
    out = [{"role": "system", "content": system}] if system else []
    for message in messages:
        texts = [b["text"] for b in message["content"] if b["type"] == "text" and b["text"].strip()]
        if message["role"] == "assistant":
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                     for b in message["content"] if b["type"] == "tool_use"]
            entry = {"role": "assistant", "content": "\n".join(texts) or None}
            if calls:
                entry["tool_calls"] = calls
            if texts or calls:
                out.append(entry)
            continue
        out += [{"role": "tool", "tool_call_id": b["tool_use_id"],
                 "content": ("ERROR: " if b.get("is_error") else "") + b["content"]}
                for b in message["content"] if b["type"] == "tool_result"]
        images = [{"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (b["media_type"], b["data"])}}
                  for b in message["content"] if b["type"] == "image"]
        images += [{"type": "file", "file": {"filename": b.get("name") or "file.pdf",
                                             "file_data": "data:application/pdf;base64," + b["data"]}}
                   for b in message["content"] if b["type"] == "document"]
        if texts or images:
            out.append({"role": "user", "content": [{"type": "text", "text": t} for t in texts] + images})
    body = {"model": model, "max_completion_tokens": max_tokens, "messages": out}
    if tools:
        body["tools"] = [{"type": "function", "function": {
            "name": t["name"], "description": t["description"], "parameters": t["input_schema"]}} for t in tools]
    return body


def from_openai(payload, model) -> ChatReply:
    choice = payload["choices"][0]
    message = choice.get("message") or {}
    content = []
    if message.get("content"):
        content.append({"type": "text", "text": message["content"]})
    if message.get("refusal"):
        content.append({"type": "text", "text": message["refusal"]})
    for call in message.get("tool_calls") or []:
        try:
            arguments = json.loads(call["function"].get("arguments") or "{}")
        except ValueError:
            arguments = {}
        content.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"],
                        "input": arguments if isinstance(arguments, dict) else {}})
    usage = payload.get("usage") or {}
    stop = ("tools" if message.get("tool_calls") else
            {"length": "length", "content_filter": "refused"}.get(choice.get("finish_reason"), "end"))
    return ChatReply(content, stop, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)),
                     "openai", payload.get("model") or model)


# ------------------------------------------------------------------ the built-in demonstration
_DIRECTIVE_RE = re.compile(r"/tool ([a-z_]{1,64}) (\{.*\})", re.DOTALL)


def mock_chat(messages, tools, arabic, summarise) -> ChatReply:
    """No model: asks the workspace for its own overview and repeats the figures. A message "/tool name {json}" calls
    that tool, which is how the whole chain, confirmation included, is exercised without a provider."""
    names = {t["name"] for t in tools}
    last = messages[-1]["content"]
    results = [b for b in last if b["type"] == "tool_result"]
    text = next((b["text"] for b in reversed(last) if b["type"] == "text"), "")
    directive = _DIRECTIVE_RE.fullmatch(text.strip())
    call = None
    if directive and directive.group(1) in names:
        try:
            call = (directive.group(1), json.loads(directive.group(2)))
        except ValueError:
            call = None
    elif not results and "business_overview" in names:
        call = ("business_overview", {"question": text[:500]})
    if call and isinstance(call[1], dict):
        content = [{"type": "tool_use", "id": "demo-%d" % len(messages), "name": call[0], "input": call[1]}]
        stop = "tools"
    else:
        figures = summarise(results[-1]["content"], arabic) if results else ""
        content = [{"type": "text", "text": figures or (
            "وضع تجريبي: لا يوجد مزوّد ذكاء اصطناعي متصل بعد، لذلك لا أستطيع الإجابة عن هذا السؤال." if arabic else
            "Demo mode: no AI provider is connected yet, so I cannot answer this question.")}]
        stop = "end"
    size = estimate_tokens("", messages, tools)
    return ChatReply(content, stop, size, max(1, len(json.dumps(content)) // 4), "mock", "mock-1")
