# -*- coding: utf-8 -*-
"""What this workspace used of the AI provider, per month (table of ``ncollection.ai.usage``).

Outside models/ for the reason concurrency.py gives: it needs a cursor of its OWN, always of the registry its caller
hands it (one database). Own cursor, because the provider's bill does not roll back: a question whose transaction
fails afterwards was still answered and paid; a streamed answer ends after the request's cursor is closed; and a long
turn must see what others used meanwhile, which its own snapshot does not show.
"""
from datetime import datetime, timezone

_ADD = """
    INSERT INTO ncollection_ai_usage (month, requests, input_tokens, output_tokens, cost_usd, create_date, write_date)
    VALUES (%s, 1, %s, %s, %s, now() AT TIME ZONE 'UTC', now() AT TIME ZONE 'UTC')
    ON CONFLICT (month) DO UPDATE SET
        requests = ncollection_ai_usage.requests + 1,
        input_tokens = ncollection_ai_usage.input_tokens + EXCLUDED.input_tokens,
        output_tokens = ncollection_ai_usage.output_tokens + EXCLUDED.output_tokens,
        cost_usd = ncollection_ai_usage.cost_usd + EXCLUDED.cost_usd,
        write_date = EXCLUDED.write_date"""


def this_month():
    return datetime.now(timezone.utc).strftime('%Y-%m')


def _figure(value, kind, most):
    """A figure of the gateway's answer: never negative, never something else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < most:
        return kind(0)
    return kind(value)


def spent(registry):
    with registry.cursor() as cr:
        cr.execute("SELECT cost_usd FROM ncollection_ai_usage WHERE month = %s", [this_month()])
        row = cr.fetchone()
    return float(row[0]) if row else 0.0


def add(registry, usage):
    """Book one call. ``usage`` is the gateway's {input_tokens, output_tokens, cost_usd}."""
    usage = usage if isinstance(usage, dict) else {}
    with registry.cursor() as cr:
        cr.execute(_ADD, [this_month(), _figure(usage.get('input_tokens'), int, 10 ** 9),
                          _figure(usage.get('output_tokens'), int, 10 ** 9),
                          _figure(usage.get('cost_usd'), float, 10 ** 6)])
