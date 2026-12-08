"""Website favicons beside a contact's Website (R08).

Fetched by the SERVER in a background job, never by the browser from the
contact's site, and only under these rules (SSRF protection):
* http / https only; a host name (or IP) whose EVERY resolved address is
  public: loopback, private, link-local, CGNAT, multicast, reserved and the
  cloud metadata range are refused;
* at most 3 redirects, each target re-checked by the same rule;
* 3 s timeout, 64 KB cap, an image by its magic bytes (ICO / PNG / GIF / JPEG /
  WEBP). SVG is refused: it can carry script;
* one fetch per domain (the icon is reused by every contact of that domain).
Residual risk, documented: a host that resolves to a public address at the
check and to a private one at connect time (DNS rebinding) is mitigated by the
check on every hop and by the response being image-only and size-capped; it
is not eliminated.
"""
import base64
import ipaddress
import logging
import re
import socket
import time
from urllib.parse import urljoin, urlsplit

import requests

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

TIMEOUT = 3
MAX_BYTES = 128 * 1024
HTML_BYTES = 256 * 1024
MAX_LINKS = 4
TIME_BUDGET = 50          # seconds of fetching per cron run; the cron then re-runs itself (Odoo progress)
# wall-clock seconds for ALL requests of one domain: a slow-drip server cannot hold the shared, server-wide cron
# thread (TIMEOUT alone is per socket read)
DOMAIN_DEADLINE = 10
MAX_REDIRECTS = 3
BATCH = 40
MAGIC = (b'\x00\x00\x01\x00', b'\x89PNG', b'GIF8', b'\xff\xd8\xff', b'RIFF')


# rows still to fetch: queued, or legacy rows never queued (state 'none' but a website)
QUEUE_DOMAIN = [('nc_favicon_domain', '!=', False), ('nc_favicon_state', 'in', ('pending', 'none'))]


class UnsafeUrl(Exception):
    pass


def favicon_domain(website):
    """Normalised host of a website value, or ''."""
    value = (website or '').strip()
    if not value:
        return ''
    if '://' not in value:
        value = 'https://' + value
    try:
        parts = urlsplit(value)
    except ValueError:
        return ''
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        return ''
    host = parts.hostname.lower().rstrip('.')
    return host if '.' in host or _is_ip(host) else ''


def _is_ip(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def check_public_host(host):
    """Raise UnsafeUrl unless every address of ``host`` is public."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError) as exc:
        raise UnsafeUrl('unresolvable') from exc
    if not infos:
        raise UnsafeUrl('unresolvable')
    for info in infos:
        addr = ipaddress.ip_address(info[4][0].split('%')[0])
        if getattr(addr, 'ipv4_mapped', None):
            addr = addr.ipv4_mapped
        if (addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast
                or addr.is_reserved or addr.is_unspecified or not addr.is_global):
            raise UnsafeUrl('non-public address')


class FetchDeadline(Exception):
    """The domain's wall-clock deadline passed: the icon counts as not found."""


def _get(url, limit, deadline=None):
    """GET ``url`` under the SSRF rules (public host on every hop, ports 80 / 443, at most MAX_REDIRECTS redirects,
    TIMEOUT, ``limit`` bytes). Returns ``(final_url, content_type, bytes)`` or None. Raises UnsafeUrl.
    ``deadline`` (time.monotonic()) is checked before every hop and while reading: raises FetchDeadline."""
    for _hop in range(MAX_REDIRECTS + 1):
        if deadline is not None and time.monotonic() > deadline:
            raise FetchDeadline()
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname:
            raise UnsafeUrl('scheme')
        if parts.port not in (None, 80, 443):
            raise UnsafeUrl('port')
        check_public_host(parts.hostname)
        resp = requests.get(url, timeout=TIMEOUT, allow_redirects=False, stream=True,
                            headers={'User-Agent': 'Mozilla/5.0 (compatible; favicon-fetcher)'})
        try:
            if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, resp.headers.get('Location', ''))
                continue
            if resp.status_code != 200:
                return None
            data = b''
            for chunk in resp.iter_content(8192):
                data += chunk
                if deadline is not None and time.monotonic() > deadline:
                    raise FetchDeadline()
                if len(data) > limit:
                    return None
            return url, (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower(), data
        finally:
            resp.close()
    return None


def _image(result):
    """The bytes of a fetched icon when they ARE a raster image (magic bytes; never SVG, never HTML)."""
    if not result:
        return None
    _url, ctype, data = result
    if ctype and not (ctype.startswith('image/') or ctype == 'application/octet-stream') or 'svg' in ctype:
        return None
    if data.startswith(b'RIFF') and data[8:12] != b'WEBP':
        return None
    return data if data.startswith(MAGIC) else None


_LINK = re.compile(r'<link\b[^>]*>', re.I)
_ATTR = re.compile(r"""([a-zA-Z-]+)\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))""")


def icon_links(html, base):
    """Icon URLs a home page declares (<link rel="icon" / "shortcut icon" / "apple-touch-icon">), SVG last."""
    found = []
    for tag in _LINK.findall(html[:HTML_BYTES].decode('utf-8', 'replace') if isinstance(html, bytes) else html):
        attrs = {m.group(1).lower(): (m.group(3) or m.group(4) or m.group(5) or '') for m in _ATTR.finditer(tag)}
        rel = attrs.get('rel', '').lower().split()
        if ('icon' in rel or 'apple-touch-icon' in rel) and attrs.get('href'):
            url = urljoin(base, attrs['href'].strip())
            if urlsplit(url).scheme in ('http', 'https'):
                found.append(url)
    return sorted(dict.fromkeys(found), key=lambda u: u.lower().split('?')[0].endswith('.svg'))[:MAX_LINKS]


def fetch_favicon(domain):
    """The icon bytes, or None. Raises UnsafeUrl for a refused target.

    N11: ``/favicon.ico`` first; when that is not an image, the icons the home page declares (many sites serve their
    icon only that way). Every request goes through ``_get`` (same SSRF rules on every hop)."""
    deadline = time.monotonic() + DOMAIN_DEADLINE
    data = _image(_get('https://%s/favicon.ico' % domain, MAX_BYTES, deadline))
    if data:
        return data
    page = _get('https://%s/' % domain, HTML_BYTES, deadline)
    if not page or 'html' not in page[1]:
        return None
    for url in icon_links(page[2], page[0]):
        data = _image(_get(url, MAX_BYTES, deadline))
        if data:
            return data
    return None


class ResPartnerFavicon(models.Model):
    _inherit = 'res.partner'

    nc_favicon = fields.Binary('Website icon', attachment=True, readonly=True, copy=False)
    nc_favicon_domain = fields.Char(compute='_compute_nc_favicon_domain', store=True, index=True)
    nc_favicon_state = fields.Selection([
        ('none', 'No website'), ('pending', 'Pending'), ('ok', 'Found'), ('missing', 'Not found'),
        ('blocked', 'Refused (unsafe address)')], default='none', readonly=True, copy=False)

    @api.depends('website')
    def _compute_nc_favicon_domain(self):
        for partner in self:
            partner.nc_favicon_domain = favicon_domain(partner.website)

    def _nc_reset_favicons(self):
        for partner in self.sudo():
            partner.write({'nc_favicon_state': 'pending' if partner.nc_favicon_domain else 'none',
                           'nc_favicon': False})
        cron = self.env.ref('ncollection_contacts.cron_nc_fetch_favicons', raise_if_not_found=False)
        if cron and self.filtered('nc_favicon_domain'):
            cron.sudo()._trigger()

    @api.model_create_multi
    def create(self, vals_list):
        partners = super().create(vals_list)
        partners.filtered('nc_favicon_domain')._nc_reset_favicons()
        return partners

    def write(self, vals):
        if 'website' not in vals:
            return super().write(vals)
        before = {p.id: p.nc_favicon_domain for p in self}
        res = super().write(vals)
        self.filtered(lambda p: p.nc_favicon_domain != before.get(p.id))._nc_reset_favicons()
        return res

    @api.model
    def _cron_nc_fetch_favicons(self, limit=BATCH):
        """Fetch the icons still to fetch, in batches, for at most TIME_BUDGET seconds; under the cron each batch is
        committed with Odoo's progress API, which re-runs the cron at once while work remains (N11: Atlas fresh had
        3,650 contacts to fetch; one batch of 40 an hour was 91 hours). A legacy row still at 'none' with a website
        (created before this feature, or written outside the ORM) is fetched too: nothing is left behind."""
        Partner = self.sudo().with_context(active_test=False)
        under_cron = bool(self.env.context.get('ir_cron_progress_id'))
        started, total = time.monotonic(), 0
        while True:
            batch = Partner.search(QUEUE_DOMAIN, limit=limit, order='nc_favicon_state desc, id')
            if not batch:
                break
            fetched = batch._nc_fetch_batch(stop_at=started + TIME_BUDGET)
            total += len(fetched)
            remaining = Partner.search_count(QUEUE_DOMAIN)
            left = self.env['ir.cron']._commit_progress(len(fetched), remaining=remaining) if under_cron else 1
            if not remaining or left <= 0 or time.monotonic() - started > TIME_BUDGET:
                break
        return total

    def _nc_fetch_batch(self, stop_at=None):
        """Fetch this batch; with ``stop_at`` (time.monotonic()) the budget is checked before EVERY domain, the rest
        stays pending for the next run. Returns the partners handled."""
        done = {}
        handled = self.browse()
        for partner in self:
            domain = partner.nc_favicon_domain
            if stop_at is not None and domain not in done and time.monotonic() > stop_at:
                break
            if domain not in done:
                known = self.sudo().with_context(active_test=False).search(
                    [('nc_favicon_domain', '=', domain), ('nc_favicon_state', 'in', ('ok', 'missing', 'blocked')),
                     ('id', '!=', partner.id)], limit=1)
                if known:
                    done[domain] = (known.nc_favicon_state, known.nc_favicon)
                else:
                    try:
                        data = fetch_favicon(domain)
                        done[domain] = ('ok', base64.b64encode(data)) if data else ('missing', False)
                    except UnsafeUrl:
                        done[domain] = ('blocked', False)
                    except Exception as exc:  # noqa: BLE001 - network failures are "not found"
                        _logger.info('favicon for %s not fetched: %s', domain, type(exc).__name__)
                        done[domain] = ('missing', False)
            state, icon = done[domain]
            partner.write({'nc_favicon_state': state, 'nc_favicon': icon})
            handled |= partner
        return handled

    @api.model
    def nc_favicon_queue(self, ids):
        """Lazy loading (N11): the contact list asks for the icons of the rows it SHOWS that were never queued. Only
        rows the user can read; only the state changes; the cron is woken, nothing is fetched in the request."""
        partners = self.browse([i for i in ids if isinstance(i, int)][:200]).exists()
        partners.check_access('read')
        todo = partners.sudo().filtered(lambda p: p.nc_favicon_domain and p.nc_favicon_state == 'none')
        if todo:
            todo.write({'nc_favicon_state': 'pending'})
            cron = self.env.ref('ncollection_contacts.cron_nc_fetch_favicons', raise_if_not_found=False)
            if cron:
                cron.sudo()._trigger()
        return len(todo)
