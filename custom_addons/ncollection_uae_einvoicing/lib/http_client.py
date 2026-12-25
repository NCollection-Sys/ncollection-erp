# -*- coding: utf-8 -*-
"""The one way an adapter reaches a provider. Pure: no Odoo. The URL is the adapter's constant, never a setting: TLS is
always verified, no redirect is followed, and an answer larger than accepted is not read to its end."""

import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import adapter_contract as contract

TIMEOUT = 30
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
MAX_SECONDS = 90  # TIMEOUT is per read: a provider that answers drop by drop would hold the worker and the route


class HttpResponse:
    def __init__(self, status, body, headers=None):
        self.status, self.body, self.headers = status, body or b'', headers or {}

    def json(self):
        return json.loads(self.body.decode('utf-8'))


def requests_transport(method, url, headers=None, body=None, timeout=TIMEOUT):
    """The real transport (``requests`` is in the Odoo image)."""
    import requests

    try:
        response = requests.request(method, url, headers=headers or {}, data=body, timeout=timeout,
                                    allow_redirects=False, verify=True, stream=True)
        chunks, size, until = [], 0, time.monotonic() + MAX_SECONDS
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                response.close()
                raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'response-too-large',
                                            'the provider answer is larger than accepted')
            if time.monotonic() > until:
                response.close()
                raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'answer-too-slow',
                                            'the provider did not finish its answer in time')
            chunks.append(chunk)
    except requests.RequestException as exc:
        raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, type(exc).__name__,
                                    'the provider could not be reached') from None
    return HttpResponse(response.status_code, b''.join(chunks), dict(response.headers))


def with_retry_after(error, response):
    """``error`` with the provider's Retry-After, given in seconds or as a date."""
    value = next((v for k, v in (response.headers or {}).items() if str(k).lower() == 'retry-after'), None)
    if value and not str(value).isdigit():
        try:
            value = max(0, int((parsedate_to_datetime(str(value)) - datetime.now(timezone.utc)).total_seconds()))
        except (ValueError, TypeError):
            value = None
    if value and str(value).isdigit():
        return contract.AdapterError(error.category, error.code, error.message, error.http_status, int(value))
    return error
