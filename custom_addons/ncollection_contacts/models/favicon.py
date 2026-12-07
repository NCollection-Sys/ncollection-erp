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
import socket
from urllib.parse import urljoin, urlsplit

import requests

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

TIMEOUT = 3
MAX_BYTES = 64 * 1024
MAX_REDIRECTS = 3
BATCH = 40
MAGIC = (b'\x00\x00\x01\x00', b'\x89PNG', b'GIF8', b'\xff\xd8\xff', b'RIFF')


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


def fetch_favicon(domain):
    """The icon bytes, or None. Raises UnsafeUrl for a refused target."""
    url = 'https://%s/favicon.ico' % domain
    for _hop in range(MAX_REDIRECTS + 1):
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
                if len(data) > MAX_BYTES:
                    return None
            return data if data.startswith(MAGIC) else None
        finally:
            resp.close()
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
        pending = self.sudo().with_context(active_test=False).search(
            [('nc_favicon_state', '=', 'pending')], limit=limit)
        done = {}
        for partner in pending:
            domain = partner.nc_favicon_domain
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
                        _logger.info('favicon for %s not fetched: %s', domain, exc)
                        done[domain] = ('missing', False)
            state, icon = done[domain]
            partner.write({'nc_favicon_state': state, 'nc_favicon': icon})
        return len(pending)
