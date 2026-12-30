# -*- coding: utf-8 -*-
"""The provider's key, in a file only the server's administrator writes.

    /run/nc-ai/provider.json   {"provider": "anthropic", "model": "...", "model_deep": "...", "key": "..."}

The file is read again when it changes, so a key is entered, replaced or removed without restarting anything. No file:
the environment decides, and with nothing there it is the built-in demonstration. A file that cannot be used (broken,
or a model without a known price) is reported in the log, never with its content, and what worked before stays.

    python3 credentials.py --model claude-haiku-5-5 < key      checks the key with the provider, then stores it
    python3 credentials.py --remove                            back to the demonstration
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_FILE = "/run/nc-ai/provider.json"
_FIELDS = {"provider": "NC_AI_PROVIDER", "model": "NC_AI_MODEL", "model_deep": "NC_AI_MODEL_DEEP",
           "key": "NC_AI_API_KEY"}


def path_of(env) -> str:
    return env.get("NC_AI_CREDENTIALS_FILE") or DEFAULT_FILE


def stamp(path):
    """Changes whenever the file does; None when there is none."""
    try:
        found = os.stat(path)
    except OSError:
        return None
    return found.st_mtime_ns, found.st_size, found.st_ino


def merged(env, path) -> dict:
    """The environment with the file's values on top. ValueError when the file is not usable."""
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not data.get("key") or not data.get("provider") or not data.get("model"):
        raise ValueError("incomplete")
    env = dict(env)
    env["NC_AI_MODEL_DEEP"] = ""
    env.update({_FIELDS[name]: str(value) for name, value in data.items() if name in _FIELDS and value})
    return env


def store(path, provider, model, key, deep=""):
    """Whole or not at all, readable by its owner only."""
    draft = path + ".new"
    handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump({"provider": provider, "model": model, "model_deep": deep, "key": key}, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(draft, path)


def ask_provider(key, model):
    """Is the key good for this model? The model's own page is read: nothing is generated and nothing is billed."""
    from providers import AnthropicProvider, ProviderError, open_provider  # noqa: PLC0415
    request = urllib.request.Request("https://%s/v1/models/%s" % (AnthropicProvider.host, model), headers={
        "x-api-key": key, "anthropic-version": AnthropicProvider._VERSION})
    try:
        with open_provider(request) as response:
            return "" if response.status == 200 else "HTTP %s" % response.status
    except urllib.error.HTTPError as exc:
        return {401: "the key was refused", 403: "the key may not use this model",
                404: "this model is not offered to this account"}.get(exc.code, "HTTP %s" % exc.code)
    except (OSError, ProviderError) as exc:
        return "the provider did not answer (%s)" % type(exc).__name__


def main(argv=None, ask=ask_provider, source=None) -> int:
    from pricing import Pricing, UnknownPrice  # noqa: PLC0415
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="claude-haiku-5-5")
    parser.add_argument("--deep", default="")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args(argv)
    path = path_of(os.environ)
    if args.remove:
        if os.path.exists(path):
            os.remove(path)
        print("REMOVED: the assistant is back to its demonstration.")
        return 0
    try:
        Pricing([args.model, args.deep], os.environ)
    except UnknownPrice as exc:
        print("NOT STORED: %s" % exc)
        return 1
    key = (source or sys.stdin).readline().strip().lstrip("\ufeff")
    if not key.startswith("sk-ant-") or not key.isascii() or not key.isprintable() or not 20 < len(key) < 400:
        print("NOT STORED: this does not look like an Anthropic API key.")
        return 1
    for model in filter(None, (args.model, args.deep)):
        problem = ask(key, model)
        if problem:
            print("NOT STORED: %s (%s)." % (problem, model))
            return 1
    store(path, "anthropic", args.model, key, args.deep)
    print("STORED: %s is active." % args.model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
