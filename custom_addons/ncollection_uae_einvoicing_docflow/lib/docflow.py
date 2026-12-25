# -*- coding: utf-8 -*-
"""The DocFlow adapter for the UAE e-invoicing engine.

Built from DocFlow's public documentation, read 2026-12-25: ``https://www.docflow.ae/api`` (REST reference) and
``https://www.docflow.ae/webhooks-api`` (webhooks). It was NEVER run against a DocFlow environment. What follows
separates what those pages say from what they leave open; nothing of the second kind is guessed.

WHAT THEY SAY
* Hosts ``https://api.docflow.ae`` and ``https://sandbox-api.docflow.ae``. ``POST /api/auth/login`` with ``email`` and
  ``password``; the answer carries ``accessToken`` and ``expiresUtc``. ``Authorization: Bearer``.
* ``POST /api/v1/invoices/ubl?companyId=<GUID>&submit=true`` takes a finished UBL Invoice or CreditNote (at most
  16 MB), validates it (XSD, PINT-AE Schematron) and queues THE EXACT BYTES. Self-billed: 389 / 261 with the
  self-billing ProfileID.
* ``GET /api/v1/invoices?companyId=&search=&page=&pageSize=`` lists ``id``, ``invoiceNo``, ``direction``, ``status``;
  ``GET /api/v1/invoices/xml/{id}/{companyId}`` returns the UBL; ``GET /api/v1/invoices/status/{id}`` the status as a
  number; ``GET /api/v1/companies/{companyId}`` the company with its TRN and network registration.
* Every JSON answer is ``{success, message, data, errors}``.
* Webhooks are signed: ``X-DocFlow-Signature: t=<unix>,v1=<hex>[,v1=...]``, HMAC-SHA256 with the Base64-decoded secret
  over ``t + "." + body``, five minutes of tolerance, any ``v1`` may match (secret rotation).

WHAT THEY LEAVE OPEN, and what this adapter does about it
* No idempotency key and no word on duplicates: before every send, and after every unknown outcome, the document is
  looked for (same number, and OUR ``cbc:UUID`` in the stored XML).
* Nothing says that the list is complete or current: not finding a document is NO PROOF that DocFlow does not hold it.
  The capability ``proof_of_absence`` is not claimed, so an unknown outcome waits for a person instead of a resend.
* The answer to a submission is not shown. An id in it is believed only after the XML stored under it is read back
  and carries our UUID; a refusal is believed only as the documented envelope with ``success: false``.
* What Received, Accepted, Rejected, Paid and Revoked mean for a sent invoice (who said so: the network, the buyer's
  provider, the buyer) is not explained: they are shown, and Rejected / Revoked call a person; no state is derived.
* Tax data reporting to the FTA, received invoices as a complete list, onboarding, request limits: not documented. The
  capabilities are not claimed. A company that must RECEIVE through its provider cannot rely on this adapter yet."""

import base64
import binascii
import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from lxml import etree

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract
from odoo.addons.ncollection_uae_einvoicing.lib.call_gate import CallGate
from odoo.addons.ncollection_uae_einvoicing.lib.http_client import requests_transport, with_retry_after

HOSTS = {'sandbox': 'https://sandbox-api.docflow.ae', 'production': 'https://api.docflow.ae'}
# the server operator's switch: without it the production host is unreachable whatever a provider record says
PRODUCTION_ENV = 'NC_DOCFLOW_ALLOW_PRODUCTION'
MAX_XML = 16 * 1024 * 1024
PAGE_SIZE, MAX_PAGES = 100, 20
TOKEN_SECONDS, TOKEN_MARGIN = 900, 60  # an unreadable expiry: log in again after a quarter of an hour
SIGNATURE_TOLERANCE = 300
CBC = '{urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2}'
GUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
# the numbers of GET /invoices/status, in the order the reference lists the names ("Issued" is shown as Pending)
STATUSES = ('Draft', 'Issued', 'Sent', 'Received', 'Accepted', 'Paid', 'Rejected', 'Revoked')
NOT_SENT_YET = ('Draft', 'Issued')
ENDED_BADLY = ('Rejected', 'Revoked')
KNOWN_ALREADY = re.compile(r'duplicat|already|exist|unique|conflict', re.IGNORECASE)
# (database, its uuid, connection, environment, company, TIN, TRN, credential hash) -> (token, until). Memory only
_TOKENS = {}


def _error(category, code, message, status=None):
    return contract.AdapterError(getattr(contract.ErrorCategory, category), code, message, http_status=status)


def _guid(value):
    value = str(value or '').strip().lower()
    return value if GUID.fullmatch(value) else ''


def _until(value, now):
    try:
        moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return now + TOKEN_SECONDS


def _uuid_and_number(xml):
    """``(cbc:UUID, cbc:ID)`` of a UBL document, or ``('', '')``."""
    try:
        root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    except (etree.XMLSyntaxError, ValueError):
        return '', ''
    return tuple((root.findtext(CBC + name) or '').strip() for name in ('UUID', 'ID'))


def _reason(envelope):
    """What DocFlow says is wrong, short and as plain text; the engine shows it to the company it is about."""
    words = [envelope.get('message')]
    errors = envelope.get('errors')
    for item in errors[:10] if isinstance(errors, list) else [errors]:
        words += [item.get('message'), item.get('code')] if isinstance(item, dict) else [item]
    text = ' / '.join(' '.join(word.split()) for word in words if isinstance(word, str) and word.strip())
    return ''.join(char for char in text if char.isprintable())[:300]


class DocflowAdapter(contract.AdapterBase):
    code = 'docflow'
    ACCOUNT_SECRETS = ('email',)
    CAPABILITIES = frozenset({'submit_invoice', 'submit_credit_note', 'submit_self_billed', 'callbacks'})

    def __init__(self, provider, secrets, transport=None, clock=time.time):
        super().__init__(provider, secrets)
        self.clock = clock
        self.environment = getattr(provider, 'nc_docflow_environment', None) or 'sandbox'
        if self.environment not in HOSTS:
            raise _error('CONFIGURATION', 'environment', 'unknown DocFlow environment')
        if self.environment == 'production' and os.environ.get(PRODUCTION_ENV) != '1':
            raise _error('CONFIGURATION', 'production-not-enabled',
                         'live DocFlow submission is not enabled on this server')
        self.base = HOSTS[self.environment]
        self.company = _guid(getattr(provider, 'nc_docflow_company', None))
        if not self.company:
            raise _error('CONFIGURATION', 'company-missing', 'the company ID at DocFlow is not set')
        self.transport = transport or CallGate(
            'docflow-%s-%s-%s' % (self.environment, self._database()[0], provider.id),
            getattr(provider, 'nc_calls_per_minute', 0) or 0).guard(requests_transport)

    # ------------------------------------------------------------------ who we are
    def _database(self):
        env = getattr(self.provider, 'env', None)
        if env is None:
            return getattr(self.provider, 'database', ''), ''
        return env.cr.dbname, env['ir.config_parameter'].sudo().get_param('database.uuid') or ''

    def _own(self):
        partner = self.provider.company_id.partner_id
        tin, trn = (partner.nc_tin or '').strip(), (partner.nc_trn or '').strip()
        if not tin:
            raise _error('CONFIGURATION', 'company-tin-missing', 'the company has no TIN')
        return tin, trn

    def _token(self, renew=False):
        email, password = self.secrets('email'), self.secrets('password')
        key = (*self._database(), self.provider.id, self.environment, self.company, *self._own(),
               hashlib.sha256(json.dumps([email, password]).encode()).hexdigest())
        cached = _TOKENS.get(key)
        if cached and not renew and cached[1] - TOKEN_MARGIN > self.clock():
            return cached[0]
        _TOKENS.pop(key, None)
        response = self.transport('POST', self.base + '/api/auth/login', {
            'Content-Type': 'application/json', 'Accept': 'application/json'},
            json.dumps({'email': email, 'password': password}).encode())
        if response.status in (400, 401, 403):
            raise _error('AUTHENTICATION', 'login-refused', 'DocFlow refused the credentials', response.status)
        if response.status != 200:
            raise self._failure(response, 'login')
        # the login answer itself is not shown in the reference: the names are read with and without the envelope
        data = self._json(response)
        data = data['data'] if isinstance(data.get('data'), dict) else data
        token = data.get('accessToken')
        if not isinstance(token, str) or not token or not token.isascii() or any(ch.isspace() for ch in token):
            raise _error('TRANSIENT', 'login-malformed', 'the login answer is malformed')
        self._read_company(token)  # nothing is asked or sent for a company that is not proven to be this one
        _TOKENS[key] = (token, _until(data.get('expiresUtc'), self.clock()))
        return token

    def _read_company(self, token):
        """The company DocFlow holds under the configured ID must be THIS company: same ID, active, same TRN."""
        response = self.transport('GET', '%s/api/v1/companies/%s' % (self.base, self.company), {
            'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}, None)
        if response.status == 403:
            raise _error('CONFIGURATION', 'company-unreadable',
                         'DocFlow does not let this login read its company, so it cannot be proven whose it is', 403)
        if response.status == 404:
            raise _error('CONFIGURATION', 'company-not-found', 'this login has no company with this ID', 404)
        data = self._data(response, 'company')
        tin, trn = self._own()
        theirs = str(data.get('trn') or '').strip()
        if _guid(data.get('id')) != self.company or not theirs.startswith(tin) or trn and theirs != trn:
            raise _error('CONFIGURATION', 'company-mismatch', 'the company at DocFlow is not this company')
        if data.get('status') != 'Active':
            raise _error('CONFIGURATION', 'company-inactive', 'the company is not active at DocFlow')
        return data

    def check_connection(self):
        data = self._read_company(self._token(renew=True))
        registration = data.get('networkRegistration')
        if not isinstance(registration, dict) or registration.get('status') != 'Registered':
            return None
        participant = str(registration.get('participantId') or '').split(':')[-1]
        if participant != self._own()[0]:
            raise _error('CONFIGURATION', 'participant-mismatch',
                         'the network registration at DocFlow is not the TIN of this company')
        return '0235:' + participant

    # ------------------------------------------------------------------ calls
    @staticmethod
    def _json(response):
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise _error('TRANSIENT', 'answer-malformed', 'the provider answer is malformed')
        return data

    def _failure(self, response, code=None):
        return with_retry_after(self.classify_error(http_status=response.status, provider_code=code), response)

    def _data(self, response, code):
        """The ``data`` object of a successful envelope."""
        if response.status != 200:
            raise self._failure(response, code)
        envelope = self._json(response)
        if envelope.get('success') is not True or not isinstance(envelope.get('data'), dict):
            raise _error('TRANSIENT', '%s-malformed' % code, 'the provider answer is malformed')
        return envelope['data']

    def _get(self, path, query=None, accept='application/json'):
        url = self.base + path + ('?' + urlencode(query) if query else '')
        for attempt in (1, 2):
            response = self.transport('GET', url, {
                'Authorization': 'Bearer ' + self._token(renew=attempt == 2), 'Accept': accept}, None)
            if response.status != 401:
                break
        return response

    # ------------------------------------------------------------------ sending
    def _stored(self, document_id):
        """``(UUID, number)`` of the XML DocFlow holds under an id, for THIS company."""
        response = self._get('/api/v1/invoices/xml/%s/%s' % (document_id, self.company), accept='application/xml')
        if response.status != 200:
            raise self._failure(response, 'xml')
        uuid, number = _uuid_and_number(response.body)
        if not uuid:
            raise _error('TRANSIENT', 'xml-malformed', 'the stored document cannot be read')
        return uuid.lower(), number

    def _find(self, request):
        """DocFlow's id of this very document, or None when it is not SEEN (which proves nothing). A document with our
        number and another identity is an error: it is never sent a second time under the same number."""
        uuid, number = _uuid_and_number(request.xml)
        if not number or uuid.lower() != request.einvoice_uuid.lower():
            raise _error('PERMANENT', 'document-unreadable', 'the document does not carry its own identity')
        for page in range(1, MAX_PAGES + 1):
            data = self._data(self._get('/api/v1/invoices', {
                'companyId': self.company, 'search': number, 'page': page, 'pageSize': PAGE_SIZE}), 'list')
            items = data.get('items')
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                raise _error('TRANSIENT', 'list-malformed', 'the provider answer is malformed')
            for item in items:
                if str(item.get('invoiceNo') or '').strip() != number or item.get('direction') == 'Incoming':
                    continue
                document_id = _guid(item.get('id'))
                if not document_id:
                    raise _error('TRANSIENT', 'list-malformed', 'a listed document has no usable id')
                if self._stored(document_id)[0] == uuid.lower():
                    return document_id
                raise _error('PERMANENT', 'number-in-use',
                             'DocFlow holds another document of this company with the same number')
            if not items or len(items) < PAGE_SIZE and page * PAGE_SIZE >= int(data.get('total') or 0):
                return None
        raise _error('TRANSIENT', 'list-too-long', 'too many documents match the number')

    def _accepted(self, request, document_id, duplicate=False, digest=None):
        return contract.SubmissionResult(
            status='accepted', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            asp_document_id=document_id, duplicate=duplicate, response_sha256=digest)

    @staticmethod
    def _failed(request, error, digest=None, not_stored=False, status='failed'):
        return contract.SubmissionResult(
            status=status, correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            error=error, response_sha256=digest, not_stored=not_stored)

    def find_submission(self, request):
        document_id = self._find(request)
        return self._accepted(request, document_id, duplicate=True) if document_id else None

    def submit(self, request):
        try:
            if len(request.xml) > MAX_XML:
                raise _error('PERMANENT', 'document-too-large', 'DocFlow takes at most 16 MB')
            known = self._find(request)
            token = None if known else self._token()
        except contract.AdapterError as exc:
            # nothing was sent. But when DocFlow holds ANOTHER document under this number, the number is not free: that
            # stays an open outcome, which only a written statement settles, so nobody sends it elsewhere by mistake
            return self._failed(request, exc, not_stored=exc.code != 'number-in-use')
        if known:
            return self._accepted(request, known, duplicate=True)
        url = '%s/api/v1/invoices/ubl?%s' % (self.base, urlencode({'companyId': self.company, 'submit': 'true'}))
        try:
            response = self.transport('POST', url, {
                'Authorization': 'Bearer ' + token, 'Accept': 'application/json',
                'Content-Type': 'application/xml'}, request.xml)
        except contract.AdapterError as exc:
            return self._failed(request, exc, not_stored=exc.code == 'rate-limited')  # our own gate: it never left
        digest = hashlib.sha256(response.body).hexdigest()
        try:
            envelope = self._json(response)
        except contract.AdapterError:
            envelope = {}
        if response.status in (401, 403):  # who asks is decided before what is asked
            return self._failed(request, self._failure(response), digest, not_stored=True)
        if envelope.get('success') is False and response.status in (400, 422):
            reason = _reason(envelope)
            if not KNOWN_ALREADY.search(reason):
                return self._failed(request, _error('REJECTED', 'refused', 'DocFlow refused the document: %s' % (
                    reason or 'no reason given'), response.status), digest, status='rejected')
            # its words suggest that it has the document or the number: nothing is concluded from them
        if envelope.get('success') is True and response.status in (200, 201, 202):
            data = envelope.get('data')
            claimed = _guid(data.get('id') if isinstance(data, dict) else data)
            try:
                proven = bool(claimed) and self._stored(claimed)[0] == request.einvoice_uuid.lower()
            except contract.AdapterError:
                proven = False  # not readable yet: the engine looks for the document before anything else happens
            if proven:
                return self._accepted(request, claimed, digest=digest)
            return self._failed(request, _error(
                'TRANSIENT', 'accepted-without-id', 'accepted, but the document is not proven yet'), digest)
        # anything else says nothing certain about what DocFlow kept
        error = self._failure(response)
        return self._failed(request, with_retry_after(_error(
            'TRANSIENT', error.code, 'no clear answer to the submission', response.status), response), digest)

    # ------------------------------------------------------------------ status
    def fetch_status(self, asp_document_id, correlation_id=None):
        document_id = _guid(asp_document_id)
        if not document_id:
            raise _error('PERMANENT', 'not-ours', 'this is no DocFlow document id')
        data = self._data(self._get('/api/v1/invoices/status/%s' % document_id), 'status')
        value = data.get('status')
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < len(STATUSES):
            value = STATUSES[value]
        if _guid(data.get('id')) != document_id or value not in STATUSES:
            raise _error('TRANSIENT', 'status-malformed', 'the status answer is malformed')
        metadata = {'docflow_status': value}
        if value in ENDED_BADLY:
            metadata['needs_review'] = 'DocFlow: %s' % value
        return contract.StatusResult(
            asp_document_id=asp_document_id, correlation_id=correlation_id, events=(contract.CallbackEvent(
                kind='exchange', status='docflow:%s' % value, correlation_id=correlation_id,
                asp_document_id=asp_document_id, occurred_at=None,
                message_id='docflow:%s:%s' % (document_id, value), metadata=metadata),),
            settled=value in ENDED_BADLY, provider_status=value, awaiting_send=value in NOT_SENT_YET)

    # ------------------------------------------------------------------ webhooks: a signed reason to look
    def verify_callback(self, headers, body):
        given = {str(key).lower(): str(value) for key, value in (headers or {}).items()}
        stamps, signatures = [], []
        for part in given.get('x-docflow-signature', '').split(',')[:12]:
            name, _sep, value = part.strip().partition('=')
            (stamps if name == 't' else signatures if name == 'v1' else []).append(value)
        try:
            if len(stamps) != 1 or not stamps[0].isascii() or not stamps[0].isdigit() \
                    or abs(self.clock() - int(stamps[0])) > SIGNATURE_TOLERANCE:
                return False
            secret = base64.b64decode(self.secrets('webhook_secret'), validate=True)
            if len(secret) != 32:
                return False
            expected = hmac.new(secret, stamps[0].encode() + b'.' + body, hashlib.sha256).hexdigest().encode()
            if not any(hmac.compare_digest(expected, value.encode('utf-8', 'replace')) for value in signatures):
                return False
            data = json.loads(body)
            # another company of the same DocFlow user is not this connection's business, however well it is signed
            return isinstance(data, dict) and _guid(data.get('companyId')) == self.company \
                and str(data.get('eventId') or '') == given.get('x-docflow-event-id')
        except (contract.AdapterError, binascii.Error, ValueError, TypeError):
            return False

    def parse_callback(self, headers, body):
        """The event says WHICH document to read again; what is true of it is read with our own login."""
        try:
            data = json.loads(body)
            kind, event_id, about = str(data['type']), str(data['eventId']), data.get('data') or {}
            if not event_id or data.get('schemaVersion') != 1 or not isinstance(about, dict):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise _error('PERMANENT', 'callback-malformed', 'the event is malformed') from None
        document_id = _guid(about.get('invoiceId'))
        if not kind.startswith('invoice.') or about.get('direction') != 'Outgoing' or not document_id:
            return []  # a test, or a received document: this adapter does not read those (see above)
        events = [contract.CallbackEvent(
            kind='trigger', status='outbound', correlation_id=None, asp_document_id=document_id,
            occurred_at=None, message_id='docflow:%s' % event_id[:100])]
        failure = about.get('error') if kind == 'invoice.send_failed' else None
        if isinstance(failure, dict):
            # the status does not move when sending failed, so reading it again would never show this
            code = str(failure.get('code') or '')
            code = code if code in ('SendFailed', 'GatewayRejected', 'OutcomeUnknown') else 'send failed'
            events.append(contract.CallbackEvent(
                kind='exchange', status='docflow:%s' % code, correlation_id=None, asp_document_id=document_id,
                occurred_at=None, message_id='docflow:%s:failed' % event_id[:100],
                metadata={'needs_review': 'DocFlow: %s' % code}))
        return events

    def fetch_inbound(self, asp_document_id):
        raise _error('CONFIGURATION', 'inbound-unsupported', 'receiving through DocFlow is not proven')

    def list_inbound(self, cursor=None):
        raise _error('CONFIGURATION', 'inbound-unsupported', 'receiving through DocFlow is not proven')


contract.register(DocflowAdapter)
