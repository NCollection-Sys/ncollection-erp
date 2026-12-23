# -*- coding: utf-8 -*-
"""The A-Cube (Platform ACube Technologies LLC, MoF accreditation 188961) adapter for the UAE e-invoicing engine.

Built against A-Cube's public OpenAPI 3.1 document ``https://docs.acubeapi.com/openapi/gov-ae-api.json`` (read again
2026-12-22, sha256 ``2b3d6859bd99b05cbb655fe69f0c822864c9280040ae32971ba5a5c9aff2d2ab``) and its public guides, and run
against its real SANDBOX since 2026-12-22 (docs/markdown/UAE_EINVOICING_ACUBE_SANDBOX.md). Production: not approved.

WHAT THE CONTRACT SAYS (facts, not guesses)
* Hosts: sandbox ``https://ae-sandbox.api.acubeapi.com``, production ``https://ae.api.acubeapi.com``; login
  ``POST https://common.api.acubeapi.com/login`` with ``email`` / ``password`` / ``environment``; a JWT valid 24
  hours, sent as ``Authorization: Bearer``.
* Outgoing: ``POST /invoices`` and ``POST /credit-notes`` take the PINT AE UBL XML (``application/xml``); 201 carries
  ``uuid``, ``status`` and the parties; 400 / 422 = refused (``violations``); 404 = the legal entity does not exist
  or this account may not act for it. There is NO idempotency key.
* Status (``GET /invoices/{uuid}``, ``GET /credit-notes/{uuid}``): processed, sending_failed, delivered and
  delivery_failed are not final (A-Cube itself sends a failed one again: it must NOT be submitted again); accepted (a
  positive Message Level Status) and rejected (a negative one) are final. A document to a predefined endpoint
  (9900000097 / 98 / 99) is accepted at once and never exchanged.
* ``GET .../{uuid}/tdd`` downloads the Tax Data Document A-Cube generated. The FTA's
  answer to it is ``reportingStatus`` of the document (documented 2026-12-22): pending, accepted, rejected, or failed
  (no answer after the last attempt). It is separate from ``status``.
* Lists are newest first, pages of at most 100, with exact ``tin``, ``direction`` and ``createdAt`` filters; the
  number filter also matches a PART of a number, so every candidate is compared here again.
* Webhooks: ``invoice.outbound``, ``credit_note.outbound``, ``invoice.inbound``, ``credit_note.inbound`` with
  ``invoiceUuid`` / ``creditNoteUuid``, and ``tax_data_document.outbound`` / ``message_level_status.inbound``;
  they may repeat and arrive out of order. Secured ONLY by a static token (no signature, no timestamp). Webhooks
  created before 2026-11-20 still send ``document.*`` with ``documentId``.

DESIGN CONSEQUENCES
* A webhook is a TRIGGER, never a fact: :meth:`parse_callback` only says WHICH document to read again, calls nothing
  and
  stores nothing; the engine reads it with our own credentials in a queued job. A forged or replayed callback can only
  cause a harmless re-read, and one about another customer's document ends as "not found".
* Duplicates: before every POST, and after every unknown outcome, the adapter looks for the document: same owner,
  number, type and recipient, and ``/source`` carrying OUR ``cbc:UUID``. If that cannot be established it never sends.
* One tenant, one scope. A-Cube's main account sees every customer of the platform, so it must never be in a tenant: a
  login that can list legal entities other than this company's own is REFUSED (:meth:`_check_scope`), every query names
  this company's TIN, and every document read is checked to be this company's.
* The base URL is chosen from two CONSTANTS by the provider's environment; no URL is ever taken from configuration or
  from a provider answer, and redirects are not followed, so the adapter cannot be pointed elsewhere (SSRF).
* TWO KINDS OF ACCOUNT (``nc_acube_account``). ``own``: the login is the tenant's (above). ``platform``: ONE account of
  the operator serves every company; its login never enters a tenant database, it is a file on the server
  (``NC_ACUBE_ACCOUNT_FILE_<ENVIRONMENT>``). That login reaches every customer, so what a tenant may touch is set on
  the server too: ``NC_ACUBE_BINDINGS_FILE_<ENVIRONMENT>`` names, per database, its ``database.uuid`` and per company
  id the TIN and legal entity uuid(s). A tenant can type any TIN into any of its companies, and a new tenant can take
  the name of a deleted one: without a binding of exactly this database and company nothing is called at all.
  A TIN is not a uuid: the pair
  is verified against ``GET /legal-entities/{uuid}`` before the first use, and every document read must carry it.
* Secrets (``email``, ``password``, ``webhook_token``) are read through the engine's secret reader on demand; the
  token is cached in memory only, never logged, never stored.
"""

import base64
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode

from odoo.addons.ncollection_uae_einvoicing.lib import adapter_contract as contract

from .call_gate import CallGate

HOSTS = {'sandbox': 'https://ae-sandbox.api.acubeapi.com', 'production': 'https://ae.api.acubeapi.com'}
LOGIN_URL = 'https://common.api.acubeapi.com/login'
# the server operator's switch: without it the production host is unreachable whatever a provider record says
PRODUCTION_ENV = 'NC_ACUBE_ALLOW_PRODUCTION'
ACCOUNT_FILE_ENV = 'NC_ACUBE_ACCOUNT_FILE_%s'  # the operator's login: {"email": ..., "password": ...}
# {"<database>": {"uuid": "<its database.uuid>",
#                 "companies": {"<company id>": {"tin": "<TIN>", "entities": ["<current uuid>", "<earlier uuid>"]}}}}
# requests per minute of the operator's account, all companies together. Unset: no limit of ours, A-Cube's 429 is
# respected in any case. A-Cube publishes no figure, so none is assumed here
CALLS_ENV = 'NC_ACUBE_CALLS_PER_MINUTE'
BINDINGS_FILE_ENV = 'NC_ACUBE_BINDINGS_FILE_%s'
CALLBACK_HEADER = 'X-NC-Webhook-Token'
TIMEOUT = 30
TOKEN_MARGIN = 600  # renew 10 minutes before the JWT's own expiry
PAGE_SIZE = 100
MAX_INBOUND_BYTES = 10 * 1024 * 1024  # = lib/inbound_parse.MAX_BYTES of the engine
CREDIT_TYPES = {'381', '81', '261'}
KINDS = ('invoices', 'credit-notes')

PREDEFINED_ENDPOINTS = {'9900000097', '9900000098', '9900000099'}  # reported, never exchanged

# A-Cube status -> engine events (kind, status). processed and the sending_* steps say nothing yet about the other side
# and are kept as unmapped events. 'accepted' and 'rejected' are the positive / negative Message Level Status.
STATUS_EVENTS = {
    'sending_failed': (('exchange', 'retrying'),),
    'delivery_failed': (('exchange', 'retrying'),),
    'delivered': (('exchange', 'delivered'),),
    'accepted': (('exchange', 'delivered'), ('mls', 'AP')),
    'rejected': (('mls', 'RE'),),
}
REPORT_ONLY_EVENTS = (('exchange', 'report_only'), ('mls', 'not_applicable'))
FINAL_STATUSES = {'accepted', 'rejected'}

# webhook event -> (collection, engine trigger)
WEBHOOKS = {
    'invoice.outbound': ('invoices', 'outbound'),
    'credit_note.outbound': ('credit-notes', 'outbound'),
    'invoice.inbound': ('invoices', 'inbound'),
    'credit_note.inbound': ('credit-notes', 'inbound'),
    'tax_data_document.outbound': (None, 'outbound'),  # the tax data of a document moved: it is read again
    'message_level_status.inbound': (None, 'outbound'),
    'document.delivered': (None, 'outbound'),  # webhooks created before 2026-11-20: documentType names the collection
    'document.received': (None, 'inbound'),
}

# the outcome of reporting to the FTA, in A-Cube's own words -> the engine's. 'pending' moves nothing
REPORTING_EVENTS = {'accepted': 'reported', 'rejected': 'report_failed', 'failed': 'report_failed'}

# (database, provider id, environment, credential fingerprint) -> (token, expires_at). Process memory only. The
# DATABASE is part of the key because the shared tenant runner serves many tenant databases in one process, where two
# tenants' provider records can carry the same id: without it one tenant could reuse another tenant's A-Cube token.
_TOKENS = {}
_REGISTERED_TRN = {}  # (environment, legal entity uuid) -> (vatTrn, read again after)
REGISTERED_TRN_SECONDS = 3600
MAX_RESPONSE_BYTES = 20 * 1024 * 1024  # any provider answer larger than this is refused, never buffered further
MAX_INBOUND_PAGES = 1000  # 100 000 documents since the last poll: beyond it the poll fails loudly, skipping nothing
# a document becomes visible some time after its createdAt, and clocks differ: every poll re-reads this much. The
# engine recognises what it already holds
INBOUND_OVERLAP = timedelta(days=2)
MAX_DUPLICATE_PAGES = 50  # the duplicate check scans at most this many pages, then fails SAFE (no blind send)


class HttpResponse:
    def __init__(self, status, body, headers=None):
        self.status, self.body, self.headers = status, body or b'', headers or {}

    def json(self):
        return json.loads(self.body.decode('utf-8'))


def requests_transport(method, url, headers=None, body=None, timeout=TIMEOUT):
    """The real transport (``requests`` is in the Odoo image). Never follows a redirect."""
    import requests

    try:
        # verify=True: TLS certificates are always checked (stated, not left to a default); no redirect is followed;
        # the body is read in chunks and refused past MAX_RESPONSE_BYTES
        response = requests.request(method, url, headers=headers or {}, data=body, timeout=timeout,
                                    allow_redirects=False, verify=True, stream=True)
        chunks, size = [], 0
        for chunk in response.iter_content(65536):
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                response.close()
                raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'response-too-large',
                                            'the provider answer is larger than accepted')
            chunks.append(chunk)
    except requests.RequestException as exc:
        raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, type(exc).__name__,
                                    'the provider could not be reached') from None
    return HttpResponse(response.status_code, b''.join(chunks), dict(response.headers))


def _is_id(value):
    return 0 < len(value) <= 64 and value.isascii() and all(ch.isalnum() or ch == '-' for ch in value)


def _instant(value):
    """An aware datetime from A-Cube's ISO 8601; a value without an offset is UTC."""
    moment = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _jwt_expiry(token):
    try:
        payload = token.split('.')[1]
        data = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        return float(data['exp'])
    except (IndexError, KeyError, TypeError, ValueError):
        return time.time() + 3600  # an unreadable expiry: renew within the hour rather than trust 24h


def _server_json(name, code):
    """A JSON object from the file the server's environment names. Its content never reaches a message."""
    path = os.environ.get(name)
    try:
        with open(path or '', encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, code,
                                    'the platform account is not set up on this server')
    return data


class AcubeAdapter(contract.AdapterBase):
    code = 'acube'
    ACCOUNT_SECRETS = ('email',)

    def __init__(self, provider, secrets, transport=None, clock=time.time):
        super().__init__(provider, secrets)
        self.transport = transport or requests_transport
        self.clock = clock
        environment = getattr(provider, 'nc_acube_environment', None) or 'sandbox'
        if environment not in HOSTS:
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'environment',
                                        'unknown A-Cube environment')
        if environment == 'production' and os.environ.get(PRODUCTION_ENV) != '1':
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'production-not-enabled',
                                        'live A-Cube submission is not enabled on this server')
        self.environment = environment
        self.base = HOSTS[environment]
        self.platform_account = getattr(provider, 'nc_acube_account', None) == 'platform'
        self.gate = None if transport else self._gate(provider)
        if self.gate:
            self.transport = self.gate.guard(self.transport)

    def _gate(self, provider):
        """One pace for everybody who uses the same A-Cube account from this server."""
        limit = os.environ.get(CALLS_ENV, '') if self.platform_account \
            else getattr(provider, 'nc_calls_per_minute', 0)
        return CallGate(
            'acube-%s-platform' % self.environment if self.platform_account
            else 'acube-%s-%s-%s' % (self.environment, self._database(), provider.id),
            int(limit) if str(limit).isdigit() else 0)

    # ------------------------------------------------------------------ authentication
    def _database(self):
        env = getattr(self.provider, 'env', None)
        return env.cr.dbname if env is not None else getattr(self.provider, 'database', None)

    def _database_uuid(self):
        env = getattr(self.provider, 'env', None)
        if env is None:
            return getattr(self.provider, 'database_uuid', None)
        return env['ir.config_parameter'].sudo().get_param('database.uuid')

    def _credentials(self):
        if not self.platform_account:
            return self.secrets('email'), self.secrets('password')
        data = _server_json(ACCOUNT_FILE_ENV % self.environment.upper(), 'platform-account-missing')
        if not (data.get('email') and data.get('password')):
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'platform-account-missing',
                                        'the platform account is not set up on this server')
        return str(data['email']), str(data['password'])

    def _bound_entities(self):
        """The legal entity uuids the SERVER assigned to this very database and company, the current one first. A name
        can be taken over by another tenant and a TIN can be typed by another company, so neither is enough."""
        bindings = _server_json(BINDINGS_FILE_ENV % self.environment.upper(), 'legal-entity-not-assigned')
        mine, identity = bindings.get(self._database()), self._database_uuid()
        companies = mine.get('companies') if isinstance(mine, dict) and identity and mine.get('uuid') == identity \
            else None
        company = companies.get(str(self.provider.company_id.id)) if isinstance(companies, dict) else None
        assigned = isinstance(company, dict) and company.get('tin') == self._own_tin()
        uuids = company.get('entities') if assigned else None
        if not isinstance(uuids, list) or not uuids or not all(isinstance(u, str) and _is_id(u) for u in uuids):
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'legal-entity-not-assigned',
                                        'no A-Cube legal entity is assigned to this company on the server')
        return [uuid.lower() for uuid in uuids]

    def _is_bound(self, uuid):
        try:
            return uuid.lower() in self._bound_entities()
        except contract.AdapterError:
            return False

    def _token(self, renew=False):
        bound = self._bound_entities() if self.platform_account else []  # nothing is called without an assignment
        email, password = self._credentials()
        # the company's TIN is part of the key: another company means another scope check (_check_scope). So is the
        # password: a token obtained with one that was changed since is never used again, in any worker
        key = (self._database(), getattr(self.provider, 'id', None), self.environment, self._own_tin(),
               tuple(bound),
               hashlib.sha256(json.dumps([email, password]).encode('utf-8')).hexdigest())
        cached = _TOKENS.get(key)
        if cached and not renew and cached[1] - TOKEN_MARGIN > self.clock():
            return cached[0]
        body = json.dumps({'email': email, 'password': password,
                           'environment': self.environment}).encode('utf-8')
        response = self.transport('POST', LOGIN_URL, {'Content-Type': 'application/json',
                                                      'Accept': 'application/json'}, body)
        if response.status in (400, 401, 403):
            _TOKENS.pop(key, None)
            raise contract.AdapterError(contract.ErrorCategory.AUTHENTICATION, 'login-refused',
                                        'A-Cube refused the credentials', http_status=response.status)
        if response.status != 200:
            raise self._with_retry_after(
                self.classify_error(http_status=response.status, provider_code='login'), response)
        try:
            token = response.json()['token']
        except (ValueError, KeyError, TypeError):
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'login-malformed',
                                        'the login answer is malformed') from None
        self._check_scope(token)
        _TOKENS[key] = (token, _jwt_expiry(token))
        return token

    def _own_tin(self):
        """The TIN of the company this provider record belongs to: the only one this adapter acts for."""
        company = getattr(self.provider, 'company_id', None)
        tin = (company.partner_id.nc_tin or '').strip() if company else ''
        if not tin:
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'company-tin-missing',
                                        'the company has no TIN')
        return tin

    def _check_scope(self, token):
        """Refuse credentials that reach beyond this company. A sub-account may not read legal entities (403); an
        account that can is accepted only when the single legal entity it holds is this company's own (a customer
        with its own A-Cube contract). The platform's main account, which sees every customer, is refused."""
        if self.platform_account:
            self._verify_entity(self._read_entity(self._bound_entities()[0], token))
            return
        response = self.transport('GET', self.base + '/legal-entities?' + urlencode({'page': 1, 'itemsPerPage': 2}),
                                  {'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}, None)
        if response.status == 403:
            return
        if response.status != 200:
            raise self._with_retry_after(self.classify_error(http_status=response.status, provider_code='scope'),
                                         response)
        entities = self._items(response)
        if [str(entity.get('tin') or '') for entity in entities] != [self._own_tin()]:
            raise contract.AdapterError(
                contract.ErrorCategory.CONFIGURATION, 'account-scope',
                'these credentials reach legal entities other than this company: use a sub-account linked to it only')

    def _read_entity(self, uuid, token):
        response = self.transport('GET', '%s/legal-entities/%s' % (self.base, uuid),
                                  {'Authorization': 'Bearer ' + token, 'Accept': 'application/json'}, None)
        if response.status == 404:
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'legal-entity-not-found',
                                        'the assigned legal entity does not exist at A-Cube', http_status=404)
        if response.status != 200:
            raise self._with_retry_after(self.classify_error(http_status=response.status, provider_code='entity'),
                                         response)
        try:
            entity = response.json()
        except ValueError:
            entity = None
        if not isinstance(entity, dict):
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'entity-malformed',
                                        'the legal entity answer is malformed')
        return entity

    def _verify_entity(self, entity):
        """The uuid and the TIN are two identifiers: that they belong together is A-Cube's word, not ours."""
        if str(entity.get('uuid') or '').lower() != self._bound_entities()[0] \
                or str(entity.get('tin') or '') != self._own_tin():
            raise contract.AdapterError(contract.ErrorCategory.CONFIGURATION, 'legal-entity-mismatch',
                                        'the assigned legal entity is not this company at A-Cube')

    def fetch_participant(self):
        """This company's legal entity as A-Cube holds it, for the administrator. None when this login may not read
        legal entities (a sub-account). Never another company's."""
        token = self._token()
        if self.platform_account:
            entity = self._read_entity(self._bound_entities()[0], token)
            self._verify_entity(entity)
        else:
            response = self._call('GET', '/legal-entities', query={'page': 1, 'itemsPerPage': 2})
            if response.status == 403:
                return None
            if response.status != 200:
                raise self._with_retry_after(self.classify_error(http_status=response.status), response)
            entity = next((row for row in self._items(response) if str(row.get('tin')) == self._own_tin()), None)
            if entity is None:
                return None
        capabilities = entity.get('enabledCapabilities')
        keys = [str(c.get('key')) for c in capabilities if isinstance(c, dict) and c.get('key')] \
            if isinstance(capabilities, list) else []
        return {'uuid': str(entity.get('uuid') or ''), 'tin': str(entity.get('tin') or ''),
                'status': str(entity.get('status') or ''), 'vat_trn': str(entity.get('vatTrn') or ''),
                'name': str(entity.get('nameEn') or ''), 'capabilities': sorted(keys),
                'enabled': bool(entity.get('isEnabled')), 'network_synced_at': str(entity.get('smpSyncAt') or '')}

    @staticmethod
    def _with_retry_after(error, response):
        value = next((v for k, v in (response.headers or {}).items() if str(k).lower() == 'retry-after'), None)
        if value and not str(value).isdigit():
            try:  # the other form HTTP allows: a date
                value = max(0, int((parsedate_to_datetime(str(value)) - datetime.now(timezone.utc)).total_seconds()))
            except (ValueError, TypeError):
                value = None
        if value and str(value).isdigit():
            return contract.AdapterError(error.category, error.code, error.message, error.http_status, int(value))
        return error

    def _call(self, method, path, body=None, content_type=None, query=None, accept='application/json'):
        url = self.base + path + ('?' + urlencode(query, doseq=True) if query else '')
        for attempt in (1, 2):
            headers = {'Authorization': 'Bearer ' + self._token(renew=attempt == 2), 'Accept': accept}
            if content_type:
                headers['Content-Type'] = content_type
            response = self.transport(method, url, headers, body)
            if response.status == 401 and attempt == 1:
                continue  # an expired / revoked token: log in once more, then give up
            return response
        return response

    # ------------------------------------------------------------------ outbound
    @staticmethod
    def _collection(type_code):
        return 'credit-notes' if str(type_code) in CREDIT_TYPES else 'invoices'

    @staticmethod
    def _document_id(collection, uuid):
        return '%s:%s' % (collection, uuid)

    @staticmethod
    def _split(asp_document_id):
        collection, _sep, uuid = (asp_document_id or '').partition(':')
        if collection not in KINDS or not uuid:
            raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'unknown-document',
                                        'not an A-Cube document id')
        return collection, uuid

    @staticmethod
    def _uuid_of(xml):
        from lxml import etree

        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        try:
            uuid = etree.fromstring(xml, parser=parser).findtext(
                '{urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2}UUID')
        except (etree.XMLSyntaxError, ValueError):
            return None
        return (uuid or '').strip().lower() or None  # a UUID is the same in either case

    # --- one shape for both collections; the deprecated names stay readable while A-Cube still sends them
    @staticmethod
    def _field(item, *names):
        return next((str(item[name]) for name in names if item.get(name)), '')

    def _uuid(self, item):
        uuid = self._field(item, 'uuid', 'invoiceId', 'creditNoteId')
        return uuid if _is_id(uuid) else ''

    @staticmethod
    def _party_id(item, role):
        """The participant id of ``role`` ('sender' / 'recipient') as '<scheme>:<id>'."""
        party = item.get(role)
        if isinstance(party, dict) and party.get('identifier'):
            return str(party['identifier'])
        return str(item.get(role + 'Identifier') or '')

    def _is_ours(self, item):
        owner = str(item.get('ownerFiscalId') or '')
        role = 'recipient' if item.get('direction') == 'incoming' else 'sender'
        party = self._party_id(item, role).split(':', 1)[-1]
        tin = self._own_tin()
        if self.platform_account and str(item.get('legalEntityUuid') or '').lower() not in self._bound_entities():
            return False  # this login sees every customer: the document must name the assigned legal entity
        return (owner or party) == tin and party in ('', tin)

    def _number_and_owner(self, request):
        from lxml import etree

        parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
        root = etree.fromstring(request.xml, parser=parser)
        number = root.findtext('{urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2}ID')
        # the OWNER of an outgoing document is the sender: the seller, or the BUYER of a self-billed document
        owner = (request.buyer_endpoint if request.self_billed else request.seller_endpoint).split(':', 1)[-1]
        if owner != self._own_tin():
            raise contract.AdapterError(contract.ErrorCategory.REJECTED, 'owner-mismatch',
                                        'not sent: the sender of the document is not the company of this provider')
        return number, owner

    def _check_registered_trn(self, request):
        """The operator's account sends in the name of the legal entity, and the XML names a VAT number a tenant types.
        It must be the one A-Cube holds for that entity, or one customer could issue under another's registration."""
        if not self.platform_account:
            return
        from lxml import etree

        root = etree.fromstring(request.xml, parser=etree.XMLParser(resolve_entities=False, no_network=True,
                                                                    load_dtd=False))
        names = {'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
                 'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2'}
        stated = {str(value).strip() for value in root.xpath(
            "cac:Accounting%sParty/cac:Party/cac:PartyTaxScheme[cac:TaxScheme/cbc:ID='VAT']/cbc:CompanyID/text()"
            % ('Customer' if request.self_billed else 'Supplier'), namespaces=names)}
        # a mismatch may be our copy: A-Cube's record is read again before the document is refused
        if stated and stated != {self._registered_trn()} and stated != {self._registered_trn(fresh=True)}:
            raise contract.AdapterError(
                contract.ErrorCategory.REJECTED, 'trn-mismatch',
                'not sent: the VAT registration number in the document is not the one A-Cube holds for the '
                'legal entity')

    def _registered_trn(self, fresh=False):
        uuid = self._bound_entities()[0]
        known = _REGISTERED_TRN.get((self.environment, uuid))
        if known and known[1] > self.clock() and not fresh:
            return known[0]
        response = self._call('GET', '/legal-entities/%s' % uuid)
        if response.status != 200:
            raise self._with_retry_after(self.classify_error(http_status=response.status, provider_code='entity'),
                                         response)
        try:
            entity = response.json()
            trn = str(entity.get('vatTrn') or '')
        except (ValueError, AttributeError):
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'entity-malformed',
                                        'the legal entity answer is malformed') from None
        self._verify_entity(entity)
        _REGISTERED_TRN[self.environment, uuid] = (trn, self.clock() + REGISTERED_TRN_SECONDS)
        return trn

    def _find_existing(self, request, collection):
        """The provider id of THIS document if A-Cube already holds it, else None. A-Cube has no idempotency key, so
        the proof is the document itself: every outgoing document of this company with the same number has its stored
        XML (``/source``) read, and the one carrying OUR ``cbc:UUID`` (engine-generated, unique per revision) is it. A
        number alone is not unique (another revision, another counterparty), so it never suppresses a send.

        FAIL SAFE: only an answer that was understood proves an absence. A list or a source that cannot be read, has
        another shape, names no UUID, or goes on beyond MAX_DUPLICATE_PAGES raises, so nothing is POSTed blind
        (SANDBOX-VERIFY: that ``/source`` keeps the UUID we sent, and how soon a stored document is listed)."""
        number, owner = self._number_and_owner(request)
        ours = self._uuid_of(request.xml)
        if not ours:
            raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'document-without-uuid',
                                        'the document carries no UUID')
        number_key = 'invoiceNumber' if collection == 'invoices' else 'creditNoteNumber'
        previous = None
        for page in range(1, MAX_DUPLICATE_PAGES + 1):
            response = self._call('GET', '/' + collection, query={
                'direction': 'outgoing', 'tin': owner, number_key: number, 'page': page, 'itemsPerPage': PAGE_SIZE})
            if response.status != 200:
                raise self._inconclusive(response.status, response)
            items = self._items(response)
            if self._last_page(items, previous):
                return None
            previous = items
            for item in items:
                # only a number that is present AND different rules a row out; everything else is decided by the
                # document itself, and a row that cannot be read is not an absence
                if self._field(item, number_key).strip().casefold() not in ('', number.strip().casefold()):
                    continue
                if not self._uuid(item):
                    raise self._inconclusive(None)
                entity = str(item.get('legalEntityUuid') or '').lower()
                if self.platform_account and entity and entity not in self._bound_entities():
                    continue  # another customer's row: never opened, and it cannot be the document we sent
                if self.platform_account and not entity:
                    raise self._inconclusive(None)  # whose it is, is not said: neither opened nor taken as an absence
                source = self._call('GET', '/%s/%s/source' % (collection, self._uuid(item)), accept='application/xml')
                if source.status != 200:
                    raise self._inconclusive(source.status, source)
                stored = self._uuid_of(source.body)
                if not stored:
                    raise self._inconclusive(None)
                if stored == ours:
                    return self._uuid(item)
        raise self._inconclusive(None)

    @staticmethod
    def _inconclusive(status, response=None):
        if status in (401, 403):  # waiting does not help: an administrator must look at the credentials
            return contract.classify_http_status(status)
        error = contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'duplicate-check-inconclusive',
                                      'whether A-Cube already holds this document could not be established',
                                      http_status=status)
        return AcubeAdapter._with_retry_after(error, response) if response is not None else error

    @staticmethod
    def _items(response):
        """The rows of a list answer. Any other shape raises: read as "no rows" it would prove an absence."""
        try:
            items = response.json()
        except ValueError:
            items = None
        if isinstance(items, dict):
            items = items.get('hydra:member', items.get('member'))
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'list-malformed',
                                        'the list answer is malformed')
        return items

    @staticmethod
    def _last_page(items, previous):
        """Nothing more to read: an empty page, or the same page again (a server that ignores ``page``). A SHORT page
        is not the end: the server may serve smaller pages than asked for."""
        return not items or items == previous

    def find_submission(self, request):
        collection = self._collection(request.type_code)
        existing = self._find_existing(request, collection)
        return self._recovered(request, collection, existing) if existing else None

    def _recovered(self, request, collection, uuid):
        return contract.SubmissionResult(
            status='accepted', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
            asp_document_id=self._document_id(collection, uuid), duplicate=True)

    def submit(self, request):
        collection = self._collection(request.type_code)
        try:
            existing = self._find_existing(request, collection)
            if not existing:
                self._check_registered_trn(request)
            token = None if existing else self._token()
        except contract.AdapterError as exc:
            if exc.code in ('trn-mismatch', 'owner-mismatch'):
                # nothing was sent, and these bytes never can be: the document needs a correction, not a retry
                return contract.SubmissionResult(
                    status='rejected', correlation_id=request.correlation_id,
                    idempotency_key=request.idempotency_key, error=exc, not_stored=True)
            return self._failed(request, exc, not_stored=True)  # nothing was sent
        if existing:
            return self._recovered(request, collection, existing)
        try:
            response = self._post(collection, request.xml, token)
        except contract.AdapterError as exc:
            # held back by our own gate: it never left. Otherwise sent, no usable answer: the outcome is UNKNOWN
            return self._failed(request, exc, not_stored=exc.code == 'rate-limited')
        digest = hashlib.sha256(response.body).hexdigest()
        if response.status in (200, 201, 202):
            try:
                uuid = self._uuid(response.json())
            except (ValueError, AttributeError, TypeError):
                uuid = ''
            if not uuid:
                return self._failed(request, contract.AdapterError(
                    contract.ErrorCategory.TRANSIENT, 'created-unreadable', 'created, but the answer is unreadable'),
                    digest)
            return contract.SubmissionResult(
                status='accepted', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
                asp_document_id=self._document_id(collection, uuid), response_sha256=digest)
        if response.status in (400, 422):
            return contract.SubmissionResult(
                status='rejected', correlation_id=request.correlation_id, idempotency_key=request.idempotency_key,
                error=contract.AdapterError(contract.ErrorCategory.REJECTED, self._violation_code(response),
                                            'A-Cube refused the document%s' % self._violation_path(response),
                                            http_status=response.status),
                response_sha256=digest)
        if response.status == 404:
            return self._failed(request, contract.AdapterError(
                contract.ErrorCategory.CONFIGURATION, 'legal-entity-not-found',
                'the legal entity is not onboarded at A-Cube, or this account is not linked to it', http_status=404),
                digest, not_stored=True)
        error = self._with_retry_after(self.classify_error(http_status=response.status), response)
        # 401 / 403 / 429 and the other 4xx are refusals before processing; a 409 may mean "I already have it" and a
        # 5xx says nothing about what was stored
        refused = 400 <= response.status < 500 and response.status not in (408, 409)
        if response.status == 409:
            error = contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'conflict',
                                          'A-Cube reports a conflict; the document is looked up', http_status=409)
        return self._failed(request, error, digest, not_stored=refused)

    def _post(self, collection, xml, token):
        """The ONE call that can create a document. Only a 401 is retried (it was not processed), nothing else."""
        headers = {'Accept': 'application/json', 'Content-Type': 'application/xml'}
        url = '%s/%s' % (self.base, collection)
        response = self.transport('POST', url, dict(headers, Authorization='Bearer ' + token), xml)
        if response.status == 401:
            try:
                token = self._token(renew=True)
            except contract.AdapterError:
                return response  # still the 401: refused, nothing stored
            response = self.transport('POST', url, dict(headers, Authorization='Bearer ' + token), xml)
        return response

    @staticmethod
    def _failed(request, error, digest=None, not_stored=False):
        return contract.SubmissionResult(status='failed', correlation_id=request.correlation_id,
                                         idempotency_key=request.idempotency_key, error=error,
                                         response_sha256=digest, not_stored=not_stored)

    @staticmethod
    def _violation_path(response):
        """Where A-Cube located the first violation (``propertyPath``): structure only, never the message text,
        and only when it looks like a path, so no document data can ride along into the attempt row."""
        try:
            path = str((response.json().get('violations') or [{}])[0].get('propertyPath') or '')
        except (ValueError, AttributeError, IndexError, TypeError):
            return ''
        return ' at %s' % path[:120] if path and all(ch.isalnum() or ch in '._[]/:-' for ch in path) else ''

    @staticmethod
    def _violation_code(response):
        """The first violation code, if any: provider codes are kept, never their free text (it may echo data)."""
        try:
            violations = response.json().get('violations') or []
            return str(violations[0].get('code') or 'violation')[:64]
        except (ValueError, AttributeError, IndexError, TypeError):
            return 'refused'

    # ------------------------------------------------------------------ status
    def _document(self, asp_document_id, direction):
        """``(collection, uuid, item)`` of ONE document, proven to be this company's and of that direction."""
        collection, uuid = self._split(asp_document_id)
        response = self._call('GET', '/%s/%s' % (collection, uuid))
        if response.status != 200:
            raise self._with_retry_after(self.classify_error(http_status=response.status), response)
        try:
            item = response.json()
            status = str(item.get('status') or '')
        except (ValueError, AttributeError):
            status = ''
        if not status:
            raise contract.AdapterError(contract.ErrorCategory.TRANSIENT, 'status-malformed',
                                        'the status answer is malformed')
        if item.get('direction') != direction or not self._is_ours(item):
            raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'not-ours',
                                        'the document is not an %s document of this company' % direction)
        return collection, uuid, item

    def fetch_status(self, asp_document_id, correlation_id=None):
        collection, uuid, item = self._document(asp_document_id, 'outgoing')
        status = str(item['status'])
        predefined = self._party_id(item, 'recipient').split(':', 1)[-1] in PREDEFINED_ENDPOINTS
        mapped = REPORT_ONLY_EVENTS if predefined and status == 'accepted' else STATUS_EVENTS.get(
            status, (('exchange', 'acube:' + status[:40]),))
        events = [contract.CallbackEvent(
            kind=kind, status=value, correlation_id=correlation_id, asp_document_id=asp_document_id, occurred_at=None,
            message_id='acube:%s:%s:%s' % (uuid, status, kind), metadata={'acube_status': status})
            for kind, value in mapped]
        tdd = self._call('GET', '/%s/%s/tdd' % (collection, uuid), accept='application/xml')
        has_tdd = tdd.status == 200 and bool(tdd.body)
        if has_tdd:
            # the document A-Cube prepared for the FTA. That it exists says nothing about the FTA's answer
            sha = hashlib.sha256(tdd.body).hexdigest()
            events.append(contract.CallbackEvent(
                kind='fta', status='tdd_available', correlation_id=correlation_id, asp_document_id=asp_document_id,
                occurred_at=None, message_id='acube:%s:tdd:%s' % (uuid, sha[:16]),
                metadata={'tdd_reference': 'acube-tdd-sha256:' + sha}, payload_sha256=sha))
        reporting = item.get('reportingStatus')
        if reporting in REPORTING_EVENTS:
            events.append(contract.CallbackEvent(
                kind='fta', status=REPORTING_EVENTS[reporting], correlation_id=correlation_id,
                asp_document_id=asp_document_id, occurred_at=None,
                message_id='acube:%s:reporting:%s' % (uuid, reporting), metadata={'acube_reporting': reporting}))
        return contract.StatusResult(
            asp_document_id=asp_document_id, correlation_id=correlation_id, events=tuple(events),
            settled=status in FINAL_STATUSES and (has_tdd or status == 'rejected') and (
                'reportingStatus' not in item or reporting in REPORTING_EVENTS),
            artifacts=(('tdd', tdd.body),) if has_tdd else (),
            incomplete=not has_tdd and (tdd.status not in (204, 404) or reporting in REPORTING_EVENTS),
            retry_after=self._with_retry_after(self.classify_error(http_status=tdd.status), tdd).retry_after
            if tdd.status == 429 else None)

    # ------------------------------------------------------------------ callbacks
    def verify_callback(self, headers, body):
        """The static token A-Cube sends (event destination ``authType=header``), compared in constant time."""
        try:
            expected = self.secrets('webhook_token')
        except contract.AdapterError:
            return False
        given = ''
        for name, value in (headers or {}).items():
            if str(name).lower() == CALLBACK_HEADER.lower():
                given = str(value)
        return bool(expected) and len(expected) >= 32 and hmac.compare_digest(given.encode(), expected.encode())

    def parse_callback(self, headers, body):
        """A TRIGGER: which document to read again (see the module docstring). Calls nothing, believes nothing."""
        try:
            data = json.loads(body.decode('utf-8'))
            event_type = str(data.get('eventType') or data.get('event') or '')
            document_type = str(data.get('documentType') or '')
            uuid = str(data.get('invoiceUuid') or data.get('creditNoteUuid') or data.get('documentId') or '')
        except (ValueError, AttributeError, UnicodeDecodeError):
            raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'malformed', 'malformed callback') from None
        if not event_type:
            raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'malformed', 'no event type')
        # without an event id the message itself is the identity: a repeated delivery is the same bytes, the next
        # change of the same document is not. Never a document id: it may be another customer's
        event_id = str(data.get('eventId') or '')[:100] or 'sha256-' + hashlib.sha256(body).hexdigest()
        # webhooks are per ACCOUNT: the operator's one announces every customer's documents to every address. ALWAYS
        # treated so: which account the provider record names is the tenant's to change, and would reopen the view
        metadata = {'event_type': event_type, 'shared_account': True,
                    'unidentified': not data.get('eventId')}
        if event_type == 'legal_entity.synchronized':
            entity = str(data.get('legalEntityUuid') or data.get('legalEntityId') or '')
            if not _is_id(entity):
                raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'malformed', 'no legal entity id')
            verified = str(getattr(self.provider, 'nc_acube_entity_uuid', '') or '').lower()
            if not (self._is_bound(entity) if self.platform_account else entity.lower() == verified):
                return []  # another customer's: acknowledged, not recorded
            return [contract.CallbackEvent(
                kind='trigger', status='participant', correlation_id=None, asp_document_id=None, occurred_at=None,
                message_id='acube:%s' % event_id, metadata=metadata)]
        if event_type not in WEBHOOKS:
            return []  # acknowledged, nothing to read
        if not uuid and event_type.startswith(('tax_data_document.', 'message_level_status.')):
            return []  # about a tax data document only, it names no invoice: the polls read the outcome
        if not _is_id(uuid):
            raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'malformed', 'no document id')
        collection, direction = WEBHOOKS[event_type]
        if collection is None:
            collection = 'credit-notes' if 'credit' in document_type or data.get('creditNoteUuid') else 'invoices'
        return [contract.CallbackEvent(
            kind='trigger', status=direction, correlation_id=None, asp_document_id=self._document_id(collection, uuid),
            occurred_at=None, message_id='acube:%s' % event_id, metadata=metadata)]

    # ------------------------------------------------------------------ inbound
    def fetch_inbound(self, asp_document_id):
        collection, uuid, item = self._document(asp_document_id, 'incoming')
        source = self._call('GET', '/%s/%s/source' % (collection, uuid), accept='application/xml')
        if source.status != 200 or not source.body:
            raise self._with_retry_after(
                self.classify_error(http_status=source.status if source.status != 200 else None), source)
        if len(source.body) > MAX_INBOUND_BYTES:
            # the same ceiling the engine's parser applies, checked BEFORE anything is archived
            raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'inbound-too-large',
                                        'the received document is larger than accepted')
        return contract.InboundDocument(
            asp_document_id=asp_document_id, message_id='acube:%s' % uuid, xml=source.body,
            sender_endpoint=self._party_id(item, 'sender') or None,
            receiver_endpoint=self._party_id(item, 'recipient') or None,
            received_at=self._field(item, 'createdAt') or None)

    def list_inbound(self, cursor=None):
        """Every incoming document of this company created since ``cursor``, from BOTH collections, all pages.

        The cursor is a JSON object: per collection, the newest ``createdAt`` seen. Pages are newest first, so a
        document arriving while they are read pushes older ones onto the next page: something is seen twice, never
        missed. The cursor moves only when every page of both collections was read, and the next poll starts
        INBOUND_OVERLAP earlier."""
        try:
            raw = json.loads(cursor or '{}')
            since = {name: _instant(raw[name]) for name in KINDS if raw.get(name)}
        except (ValueError, TypeError, AttributeError):
            since = {}  # an unreadable or older cursor: read everything again, the engine dedupes
        ids = []
        for collection in KINDS:
            newest = since.get(collection)
            query = {'direction': 'incoming', 'tin': self._own_tin(), 'itemsPerPage': PAGE_SIZE}
            if newest:
                query['createdAt[gte]'] = (newest - INBOUND_OVERLAP).isoformat()
            previous = None
            for page in range(1, MAX_INBOUND_PAGES + 1):
                response = self._call('GET', '/' + collection, query=dict(query, page=page))
                if response.status != 200:
                    raise self._with_retry_after(self.classify_error(http_status=response.status), response)
                items = self._items(response)
                if self._last_page(items, previous):
                    break
                previous = items
                for item in items:
                    if item.get('direction') != 'incoming' or not self._is_ours(item) or not self._uuid(item):
                        continue
                    asp_id = self._document_id(collection, self._uuid(item))
                    if asp_id not in ids:
                        ids.append(asp_id)
                    try:
                        created = _instant(item.get('createdAt'))
                    except (ValueError, TypeError):
                        continue
                    newest = max(newest, created) if newest else created
            else:
                raise contract.AdapterError(contract.ErrorCategory.PERMANENT, 'inbound-backlog',
                                            'more received documents than one poll reads')
            if newest:
                since[collection] = newest
        ids.sort(key=lambda asp_id: asp_id.startswith('credit'))  # invoices before the credit notes that correct them
        return ids, json.dumps({name: value.isoformat() for name, value in since.items()}, sort_keys=True)


contract.register(AcubeAdapter)
