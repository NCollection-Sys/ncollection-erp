# -*- coding: utf-8 -*-
"""Client for the AI gateway satellite (P5-T03 / #60).

HTTP ONLY — THIS IS THE ARCHITECTURAL BOUNDARY
----------------------------------------------
The gateway is a separate container (P5-T02 / #59). This module talks to it over
HTTP and MUST NOT import anything from `satellites/`. That is not stylistic:
ARCHITECTURE_DATA_PLATFORM §10.3 says satellites are extracted precisely so they
"should not share a process with the ORM", and §10.4 has them reachable over
"Odoo public interfaces" only. An import would collapse the process boundary
that makes the topology worth having.

The satellite holds the provider keys. This module holds none, sends none, and
has no idea which provider is configured.

WHY THE TENANT CALLS OUT TO A CONTAINER RATHER THAN CALLING THE PROVIDER
-----------------------------------------------------------------------
ARCHITECTURE_SECURITY §11: "no tenant DB makes any outbound call". The call this
module makes is to a service on the internal compose network — it never leaves
the host. Only the satellite has a route to the internet, and only for one
allowlisted host.

NOT ON THE CRON WORKER
----------------------
§11 also warns that a held-open call must not starve the cron worker (#310,
`max_cron_threads = 1`). Calls here are synchronous and user-initiated by
design; queued/async invocation is P5-T04's problem, not this module's. The
deadline below bounds the damage if one is made from somewhere it should not be.
"""
import hashlib
import logging
import hmac
import json
import os
import time
import urllib.error
import urllib.request

from odoo import api, models
from odoo.exceptions import UserError

# Mirrors the satellite's own bounds (satellites/ai_gateway/providers.py), which
# in turn mirror config_sync.py. Three copies of one number would drift; the
# comment is the link until there is a shared config surface worth building.
_TIMEOUT = 30

# ---------------------------------------------------------------------------
# PER-TENANT REQUEST SIGNING (#373)
# ---------------------------------------------------------------------------
# The gateway used to believe whatever `tenant` a caller put in the body, so
# anything able to reach ai-gateway:8080 could spend another workspace's AI
# allowance and misattribute its audit trail.
#
# The scheme is NOT invented here. ARCHITECTURE_SECURITY specifies it for the
# config-sync channel and AI_PLATFORM_DESIGN §7 lists it as prior art Phase 5
# "must reuse rather than reinvent":
#
#     per-tenant key = HMAC-SHA256(master, label || tenant)
#
# Only the master is stored. Per-tenant keys are derived on both sides and
# never written anywhere, so a leak authenticates one tenant rather than the
# platform, and rotating the master rotates everyone.
#
# WHY THIS IS DUPLICATED, KNOWINGLY. The identical three lines live in
# satellites/ai_gateway/tenant_auth.py. This module MUST NOT import them,
# which test_isolation.py::test_the_addon_never_imports_from_the_satellite now
# actually asserts — three comments claimed it did before it was written.
# The copy is deliberate; the drift it invites is guarded by invariants.py's
# rule_ai_gateway_kdf_agrees, which EXECUTES both implementations and compares
# their output, so a reordered concatenation fails CI even though every
# substring is still present.
_logger = logging.getLogger(__name__)
_GATEWAY_KEY_ENV = 'NC_AI_GATEWAY_KEY'
_KDF_LABEL = b'nc-ai-gateway:'
_HEADER_TIMESTAMP = 'X-NC-Timestamp'
_HEADER_SIGNATURE = 'X-NC-Signature'


def _derive_tenant_key(master, tenant):
    """Mirror of tenant_auth.derive_tenant_key. Keep the two identical."""
    return hmac.new(master.encode(), _KDF_LABEL + tenant.encode(),
                    hashlib.sha256).digest()


def _sign(master, tenant, timestamp, body):
    """Mirror of tenant_auth.sign. Signs the timestamp AND the body.

    The timestamp is inside the signed material, not merely beside it —
    otherwise a captured body is replayable forever with a fresh stamp.
    """
    key = _derive_tenant_key(master, tenant)
    return hmac.new(key, timestamp.encode() + b'.' + body,
                    hashlib.sha256).hexdigest()


_MAX_RESPONSE_BYTES = 256 * 1024
# A streamed answer is bounded as a whole as well as per line.
_MAX_STREAM_BYTES = 512 * 1024
# One turn with tools: the gateway allows the provider 90 seconds.
_CHAT_TIMEOUT = 100
_MAX_CHAT_BYTES = 4 * 1024 * 1024

_DEFAULT_URL = 'http://ai-gateway:8080'


class AiGatewayClient(models.AbstractModel):
    """Thin HTTP client. All policy — budgets, breaker, provider — is the
    satellite's; this module must not re-implement any of it, or the two will
    eventually disagree about whether a request was allowed."""

    _name = 'ncollection.ai.gateway'
    _description = 'AI gateway satellite client (HTTP, no provider keys)'

    def _base_url(self):
        return self.env['ir.config_parameter'].sudo().get_param(
            'ncollection_ai.gateway_url', _DEFAULT_URL).rstrip('/')

    def _external_ok(self):
        """The platform's permission to send (pseudonymised) business context to a third-party provider. It travels
        inside the signed body, and the gateway refuses a real provider without it."""
        return self.env['ir.config_parameter'].sudo().get_param('ncollection_ai.external_provider_authorized',
                                                                '') == 'True'

    @api.model
    def _chat(self, system, messages, tools, max_tokens=4096, deep=False):
        """One turn of a conversation with tools. ``system``, ``messages`` and ``tools`` are already SANITISED."""
        body = json.dumps({
            'tenant': self.env.cr.dbname, 'system': system, 'messages': messages, 'tools': tools,
            'max_tokens': max_tokens * (3 if deep else 1), 'deep': bool(deep), 'external_ok': self._external_ok(),
        }, default=str).encode('utf-8')
        request = self._signed('/v1/chat', body)
        try:
            with urllib.request.urlopen(request, timeout=_CHAT_TIMEOUT) as response:
                reply = json.loads(response.read(_MAX_CHAT_BYTES).decode('utf-8'))
                if not isinstance(reply.get('content'), list):
                    raise ValueError
                return reply
        except urllib.error.HTTPError as exc:
            raise UserError(self._http_error_message(exc)) from None
        except urllib.error.URLError as exc:
            _logger.warning("AI gateway not reachable: %s", exc.reason)
            raise UserError(self.env._("The AI service did not answer. Please try again in a moment.")) from None
        except (ValueError, OSError):
            raise UserError(self.env._("The AI service returned an unreadable response.")) from None

    def _signed_request(self, path, prompt, max_tokens):
        """Build the signed POST for the streaming endpoint (same signing as _complete)."""
        # The tenant name identifies the budget bucket. env.cr.dbname IS the
        # tenant on this platform (db-per-tenant), so there is nothing to look
        # up and nothing a caller could spoof by passing the wrong value.
        body = json.dumps({
            'tenant': self.env.cr.dbname,
            'prompt': prompt,
            'max_tokens': max_tokens,
            'external_ok': self._external_ok(),
        }).encode('utf-8')
        return self._signed(path, body)

    def _signed(self, path, body):
        # Every call to the model passes here, whichever screen or old endpoint asked.
        if not self.env['ncollection.ai.assistant']._licensed():
            raise UserError(self.env._("The AI assistant is not part of this workspace's plan."))
        """The POST for ``path``, signed as THIS database."""
        master = os.environ.get(_GATEWAY_KEY_ENV, '')
        if not master:
            # Neutral for the user; the configuration detail is on the administrator's AI Readiness screen.
            _logger.warning("AI request refused: %s is not set on this server", _GATEWAY_KEY_ENV)
            raise UserError(self.env._(
                "The AI assistant is not available on this workspace yet. Nothing was sent. "
                "A Workspace Administrator can see why under Settings > AI Assistant."))
        timestamp = '%d' % int(time.time())
        return urllib.request.Request(
            '%s%s' % (self._base_url(), path), data=body, method='POST',
            headers={
                'content-type': 'application/json',
                _HEADER_TIMESTAMP: timestamp,
                _HEADER_SIGNATURE: _sign(master, self.env.cr.dbname,
                                         timestamp, body),
            })

    def _http_error_message(self, exc):
        """The gateway's own friendly error text (it carries no tenant content)."""
        try:
            detail = json.loads(exc.read().decode('utf-8'))
            return detail.get('message') or detail.get('error')
        except (ValueError, OSError):
            return 'HTTP %s' % exc.code

    @api.model
    def _stream(self, prompt, max_tokens=1024):
        """Stream a SANITISED prompt: yields ``{'delta': text}`` events, then
        one ``{'done': True, 'usage': {...}}``.

        Admission (auth, budget, breaker) is decided by the gateway BEFORE its
        first byte, so a refusal raises UserError here exactly as _complete
        does, before this generator yields anything. After the first byte an
        in-band error line or a stream that ends without ``done`` is a
        failure too: an answer cut mid-sentence is never presented as complete.
        Reads are line-bounded and total-bounded.
        """
        request = self._signed_request('/v1/stream', prompt, max_tokens)
        try:
            response = urllib.request.urlopen(request, timeout=_TIMEOUT)
        except urllib.error.HTTPError as exc:
            raise UserError(self._http_error_message(exc)) from None
        except urllib.error.URLError as exc:
            raise UserError(self.env._(
                "The AI service is not reachable (%s). If this is a development "
                "environment, start it with `make ai-up`.", exc.reason
            )) from None
        # Translated NOW, inside the request: the returned generator is consumed
        # after the request's cursor is closed, where a translation lookup
        # would fail. Plain strings are all it needs.
        messages = {
            'too_long': self.env._(
                "The AI answer was longer than allowed and was stopped."),
            'unreadable': self.env._(
                "The AI service returned an unreadable response."),
            'provider': self.env._("The AI provider returned an error."),
            'cut_off': self.env._(
                "The AI answer was cut off before it finished. Nothing was saved."),
        }
        return self._stream_events(response, messages)

    @staticmethod
    def _stream_events(response, messages):
        total = 0
        finished = False
        try:
            with response:
                while True:
                    line = response.readline(_MAX_RESPONSE_BYTES)
                    if not line:
                        break
                    total += len(line)
                    if total > _MAX_STREAM_BYTES:
                        raise UserError(messages['too_long'])
                    try:
                        event = json.loads(line.decode('utf-8'))
                    except ValueError:
                        raise UserError(messages['unreadable']) from None
                    if event.get('error'):
                        raise UserError(event.get('message') or messages['provider'])
                    if event.get('done'):
                        finished = True
                    yield event
        except OSError:
            raise UserError(messages['unreadable']) from None
        if not finished:
            raise UserError(messages['cut_off'])

    @api.model
    def _complete(self, prompt, max_tokens=1024):
        """Send a SANITISED prompt to the gateway. Returns its JSON payload.

        The caller is responsible for having sanitised already — see
        ncollection.ai.pii. This module deliberately does not sanitise: doing it
        in two places means one of them eventually stops matching the policy,
        and §5 puts the policy tenant-side in one auditable place.
        """
        # The tenant name identifies the budget bucket. env.cr.dbname IS the
        # tenant on this platform (db-per-tenant), so there is nothing to look
        # up and nothing a caller could spoof by passing the wrong value.
        body = json.dumps({
            'tenant': self.env.cr.dbname,
            'prompt': prompt,
            'max_tokens': max_tokens,
            'external_ok': self._external_ok(),
        }).encode('utf-8')

        # Sign as THIS database. env.cr.dbname is the tenant identity under
        # db-per-tenant, and it is not caller-supplied — there is nothing here
        # for a caller to spoof, which is why the claim is worth signing.
        master = os.environ.get(_GATEWAY_KEY_ENV, '')
        if not master:
            # Neutral for the user; the configuration detail is on the administrator's AI Readiness screen.
            _logger.warning("AI request refused: %s is not set on this server", _GATEWAY_KEY_ENV)
            raise UserError(self.env._(
                "The AI assistant is not available on this workspace yet. Nothing was sent. "
                "A Workspace Administrator can see why under Settings > AI Assistant."))
        timestamp = '%d' % int(time.time())
        request = urllib.request.Request(
            '%s/v1/complete' % self._base_url(), data=body, method='POST',
            headers={
                'content-type': 'application/json',
                _HEADER_TIMESTAMP: timestamp,
                _HEADER_SIGNATURE: _sign(master, self.env.cr.dbname,
                                         timestamp, body),
            })

        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
                return json.loads(
                    response.read(_MAX_RESPONSE_BYTES).decode('utf-8'))
        except urllib.error.HTTPError as exc:
            # The gateway's error bodies are deliberately friendly and carry no
            # tenant content (P5-T02), so surfacing the message is safe and
            # useful — a user hitting their AI allowance should be told that,
            # not shown a stack trace.
            try:
                detail = json.loads(exc.read().decode('utf-8'))
                message = detail.get('message') or detail.get('error')
            except (ValueError, OSError):
                message = 'HTTP %s' % exc.code
            # NOT wrapped in self.env._(): `message` is the gateway's own
            # error text, so there is no msgid for it in any catalogue and
            # the call was a no-op that read as though it did something.
            raise UserError(message) from None
        except urllib.error.URLError as exc:
            # Most often: the satellite is not running. That is a normal state —
            # it is an opt-in overlay — so the message says so rather than
            # leaving someone to debug a socket error.
            raise UserError(self.env._(
                "The AI service is not reachable (%s). If this is a development "
                "environment, start it with `make ai-up`.", exc.reason
            )) from None
        except (ValueError, OSError) as exc:
            raise UserError(self.env._(
                "The AI service returned an unreadable response (%s).",
                type(exc).__name__)) from None
