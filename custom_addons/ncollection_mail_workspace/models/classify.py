"""Email Marketing R04-C: what a synchronised e-mail really is.

Fresh Origin's dashboard listed "Undelivered Mail Returned to Sender" and the company's own "Follow-up" messages as
customer REPLIES. Root cause: every IMAP row was stored as received, and ``is_reply`` was simply "has In-Reply-To or a
parent" - a delivery-status report quotes the original's Message-ID, and a copy of one's own sent mail (Sent folder, or
the company address in To/Cc) answers the same thread. Classification is therefore decided from evidence, in order:

1. outgoing - it sits in Sent / Drafts, its sender is one of the workspace's own mailboxes, or this mailbox already
   holds the same Message-ID as a message written here;
2. bounce   - a delivery-status notification (RFC 3464 ``multipart/report; report-type=delivery-status``, a
   ``message/delivery-status`` part, ``X-Failed-Recipients``), or sent by the mail system (MAILER-DAEMON / postmaster);
3. auto     - ``Auto-Submitted`` other than ``no`` (RFC 3834), ``X-Autoreply`` / ``X-Autorespond``, or
   ``Precedence: auto_reply / bulk / junk``;
4. reply    - an external correspondent answering a known message (a parent in this mailbox, or In-Reply-To /
   References naming one);
5. new      - everything else.

The subject is never evidence. Nothing is hidden or deleted: the class only decides the label and which counters and
dashboard lists a row belongs to.
"""
from odoo.tools import email_normalize

SYSTEM_LOCALPARTS = frozenset({'mailer-daemon', 'postmaster', 'mail-daemon', 'maildaemon'})
AUTO_PRECEDENCE = frozenset({'auto_reply', 'bulk', 'junk'})
OUT_FOLDERS = frozenset({'sent', 'drafts'})


def _localpart(address):
    return (address or '').split('@', 1)[0].strip().lower()


def is_system_sender(address):
    return _localpart(email_normalize(address or '') or address) in SYSTEM_LOCALPARTS


def _header(parsed, name):
    try:
        return str(parsed.get(name, '') or '').strip().lower()
    except Exception:  # noqa: BLE001 - a malformed header is simply absent
        return ''


def is_delivery_report(parsed):
    if parsed is None:
        return False
    ctype = parsed.get_content_type() if hasattr(parsed, 'get_content_type') else ''
    if ctype == 'multipart/report' and 'delivery-status' in _header(parsed, 'content-type'):
        return True
    if _header(parsed, 'x-failed-recipients'):
        return True
    try:
        return any(part.get_content_type() in ('message/delivery-status', 'message/global-delivery-status')
                   for part in parsed.walk())
    except Exception:  # noqa: BLE001
        return False


def is_automatic(parsed):
    if parsed is None:
        return False
    auto = _header(parsed, 'auto-submitted')
    if auto and auto != 'no':
        return True
    if _header(parsed, 'x-autoreply') or _header(parsed, 'x-autorespond'):
        return True
    return _header(parsed, 'precedence') in AUTO_PRECEDENCE


def delivery_failure(parsed):
    """REQ-05: what a delivery notification PROVES. Returns (hard, recipients): hard only with evidence of a permanent
    failure - an RFC 3464 ``Action: failed`` / ``Status: 5.x.x`` field, or an ``X-Failed-Recipients`` header; a delay
    (``Action: delayed``, ``4.x.x``) is a soft bounce and changes no statistic. Recipients come from the report's
    ``Final-Recipient`` / ``Original-Recipient`` fields or ``X-Failed-Recipients``."""
    if parsed is None:
        return False, []
    recipients, hard = [], False
    failed_header = _header(parsed, 'x-failed-recipients')
    if failed_header:
        hard = True
        recipients += [a for a in (email_normalize(x) for x in failed_header.split(',')) if a]
    try:
        parts = [p for p in parsed.walk()
                 if p.get_content_type() in ('message/delivery-status', 'message/global-delivery-status')]
    except Exception:  # noqa: BLE001
        parts = []
    for part in parts:
        try:
            payload = part.get_payload()
            if isinstance(payload, list):
                text = '\n'.join(str(p) for p in payload)
            else:
                text = part.get_payload(decode=True) or payload or ''
                text = text.decode('utf-8', 'replace') if isinstance(text, bytes) else str(text)
        except Exception:  # noqa: BLE001
            continue
        for line in text.splitlines():
            name, _sep, value = line.partition(':')
            name, value = name.strip().lower(), value.strip()
            if name == 'action' and value.lower() == 'failed':
                hard = True
            elif name == 'status' and value[:1] == '5':
                hard = True
            elif name in ('final-recipient', 'original-recipient'):
                address = email_normalize(value.split(';', 1)[-1].strip())
                if address and address not in recipients:
                    recipients.append(address)
    return hard, recipients


def classify(*, sender, own_addresses, folder_kind, has_parent, in_reply_to, references,
             same_id_written_here=False, parsed=None):
    """One of new / reply / outgoing / bounce / auto. ``parsed`` is the email.message (None for legacy rows whose
    headers were not kept: then only the stored sender, folder and thread links are evidence)."""
    address = email_normalize(sender or '')
    if folder_kind in OUT_FOLDERS or (address and address in own_addresses) or same_id_written_here:
        return 'outgoing'
    if is_delivery_report(parsed) or is_system_sender(sender):
        return 'bounce'
    if is_automatic(parsed):
        return 'auto'
    if has_parent or (in_reply_to or '').strip() or (references or '').strip():
        return 'reply'
    return 'new'


def returned_message_ids(parsed):
    """Message-IDs of the e-mail a delivery report returns (its ``message/rfc822`` or ``text/rfc822-headers``
    part). Bounded: at most 5 parts are read."""
    if parsed is None:
        return []
    found = []
    try:
        parts = [p for p in parsed.walk() if p.get_content_type() in ('message/rfc822', 'text/rfc822-headers')][:5]
    except Exception:  # noqa: BLE001
        return []
    for part in parts:
        try:
            payload = part.get_payload()
            if isinstance(payload, list):
                inner = payload[0] if payload else None
                value = inner.get('Message-ID') if inner is not None else None
            else:
                text = part.get_payload(decode=True) or b''
                text = text.decode('utf-8', 'replace') if isinstance(text, bytes) else str(text)
                value = None
                for line in text.splitlines():
                    if line.lower().startswith('message-id:'):
                        value = line.split(':', 1)[1]
                        break
        except Exception:  # noqa: BLE001
            continue
        value = (str(value or '')).strip()
        if value and value not in found:
            found.append(value)
    return found
