# -*- coding: utf-8 -*-
"""Per-tenant workspace configuration (P1-T09).

One record per tenant database, written by the provisioning pipeline
(P2-T01) and kept in sync on plan changes (P2-T03). The tenant itself
never edits it (ACL: write restricted to base.group_system).

This model feeds Ring 1 of license defense-in-depth (menu visibility,
see models/ir_ui_menu.py). Ring 2 (ORM enforcement, P1-T10) will consume
the same record.
"""

import logging
import os

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

# The only fields the platform config-sync channel (P2-T03) may push. Any other
# key in an inbound sync payload is rejected — the RPC service account can write
# nothing else on this model, and this method is its single entry point.
# Tenant-side crons the PLATFORM depends on staying alive (#262).
#
# Odoo deactivates a cron by itself after MIN_FAILURE_COUNT_BEFORE_DEACTIVATION
# (5) failures spanning MIN_DELTA_BEFORE_DEACTIVATION (7 days) — verified in
# odoo/addons/base/models/ir_cron.py. So a misconfigured compliance job does not
# just fail loudly, it eventually switches ITSELF OFF and goes quiet. A tenant
# module cannot see the fleet, so the tenant reports and the platform watches.
#
# Referenced by xml-id and resolved softly: ncollection_core must not depend on
# ncollection_auth (a tenant may legitimately not have it yet — see #218), so an
# unresolvable id means "not installed", which is NOT a fault.
REQUIRED_CRON_XMLIDS = (
    'ncollection_auth.cron_gc_auth_log',
)

_SYNCABLE_FIELDS = frozenset({
    'allowed_module_names', 'plan_code', 'subscription_status', 'max_users', 'settings_policy',
})

# Platform-pushed ECB exchange rate (#308). Like the brand keys these are NOT
# stored on workspace.config -- they are applied to res.currency.rate and then
# dropped before the licensing whitelist runs. The platform sends ECB's raw
# `USD per EUR`; we derive against THIS tenant's own base currency, so the
# CBUAE peg constant never has to leave ncollection_account_localization_uae.
_RATE_APPLY_FIELDS = frozenset({'ecb_usd_per_eur', 'ecb_rate_date'})

# The platform's System Branding (name, short name, title, colours, logos, favicon): the system identity is the
# platform's, so every tenant shows the platform's, not the defaults it was seeded with. Applied by
# ncollection_branding's own whitelisted, validated write, then dropped before the licensing whitelist runs.
_SYSTEM_BRANDING_KEY = 'nc_system_branding'
# N04: the platform's sign-in page content (System Branding > Login Page Content), sent only to a tenant that
# advertised accepts_login_content; applied by ncollection_branding's own validated write.
_LOGIN_CONTENT_KEY = 'nc_login_content'

# The company's contact details as entered on the platform's Tenants record. Applied override-if-placeholder: only a
# field that is empty or still holds what ncollection_branding shipped (data/res_company_data.xml) is written, so a
# value the Owner entered is never replaced.
_COMPANY_IDENTITY_KEY = 'nc_company_identity'
_COMPANY_IDENTITY_FIELDS = ('email', 'phone', 'website')
_COMPANY_PLACEHOLDERS = {'email': ('noreply@ncollection.com',), 'website': ('https://ncollection.com',
                                                                            'http://ncollection.com')}
# The outgoing sender ncollection_branding once seeded as system parameters (data/system_parameters.xml): every email
# of the workspace left "from noreply@ncollection.com". Removed where they still hold exactly that value, so Odoo's own
# default sender applies; a value an operator set is kept.
_PLACEHOLDER_MAIL_PARAMS = {
    'mail.default.from': 'noreply@ncollection.com',
    'mail.default.from_filter': 'ncollection.com',
}

# Deliberately duplicated from ncollection_saas rather than imported: this module
# does NOT depend on the platform addon, and more importantly validation belongs
# on the side that holds the privilege. The platform checked this band before
# storing -- but the sudo() write happens HERE, and a caller with a valid tenant
# bearer can send a payload of nothing but rate keys, skipping the platform
# entirely. res.currency.rate's only core constraint is CHECK (rate>0), so
# without this any positive float would be accepted and would misprice every
# foreign-currency invoice in the tenant.
_RATE_MIN = 0.1
_RATE_MAX = 10.0

# White-label reseller branding (P3/P10-T09): the platform may cascade a
# reseller's brand onto the tenant's company alongside the licensing sync. These
# keys are NOT stored on workspace.config — they are applied to res.company's
# nc_* branding fields (owned by ncollection_branding, on which this module
# already depends), then dropped before the licensing whitelist runs. Applied
# override-if-default so a tenant that later customises its own theme is never
# clobbered by a reconcile push. Same authenticated per-tenant channel + the same
# res.company ORM write (so the hex ValidationError still guards CSS injection).
_BRAND_APPLY_FIELDS = {
    'brand_primary_color': 'nc_primary_color',
    'brand_secondary_color': 'nc_secondary_color',
    'brand_sidebar_color': 'nc_sidebar_color',
    'brand_login_background': 'nc_login_background',
}


class WorkspaceConfig(models.Model):
    _name = 'ncollection.workspace.config'
    _description = 'Workspace Configuration'

    allowed_module_names = fields.Text(
        string='Allowed Modules',
        help='Comma-separated technical names of the menu-owning modules '
             'licensed by the plan, e.g. "crm,sale,account". Use the module '
             'that owns the app\'s ROOT MENU xml-id (sale, not '
             'sale_management). Empty = no filtering (fail-open).',
    )
    plan_code = fields.Char(
        help='Plan code as defined on the platform (e.g. STARTER).',
    )
    subscription_status = fields.Char(
        help='Subscription status pushed by the platform (e.g. trial, '
             'active, suspended, expired). Deliberately a free Char: the '
             'tenant addon must not couple to platform-layer enums.',
    )
    max_users = fields.Integer(
        help='Maximum number of ACTIVE internal users allowed by the plan, '
             'pushed by the platform (P2-T01/P2-T03 contract, like the other '
             'fields here). 0 or unset = unlimited (fail-open).',
    )

    def _compute_display_name(self):
        for config in self:
            config.display_name = self.env._('System')

    @api.model_create_multi
    def create(self, vals_list):
        # Access first, invariants second: an unauthorized caller must get
        # AccessError, never a ValidationError that leaks record state.
        self.browse().check_access('create')
        if self.search_count([]) + len(vals_list) > 1:
            raise ValidationError(self.env._(
                'Only one workspace configuration record may exist per '
                'tenant database.'
            ))
        records = super().create(vals_list)
        self.env.registry.clear_cache()
        return records

    def write(self, vals):
        # The four entitlement fields are the PLATFORM's decision (pushed by config sync, set by provisioning, edited
        # by the platform administrator on the platform's own database). A tenant Owner, who implies
        # base.group_system, must not widen their own licence by writing them: Rule 4 at the ORM, not just in a view.
        if not self.env.su and _SYNCABLE_FIELDS & set(vals):
            user = self.env.user
            if not (user.has_group('ncollection_core.group_config_sync')
                    or self.env['res.users']._nc_actor_is_platform_admin()):
                raise AccessError(self.env._(
                    "Your plan and licence are set by NCollection, not from inside your workspace."))
        result = super().write(vals)
        if 'settings_policy' in vals:
            self.env['ncollection.settings.policy'].sudo()._nc_apply_capabilities()
        # Menu visibility (and its ormcached layers, including
        # ir.ui.menu.load_menus) must recompute after any config change.
        self.env.registry.clear_cache()
        return result

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache()
        return result

    @api.model
    def _nc_repair_legacy_base_url(self):
        """Replace this database's ``web.base.url`` when it is the RETIRED dev-template value.

        Provisioning used to write ``http://<db>.localhost:8069`` here, and password-reset and notification links
        are built from it. A tenant keeps that address unless it is moved to the platform's base domain. This replaces
        exactly that value, only when the deployment states its domain (NC_BASE_DOMAIN), and only with this database's
        own name as the label: no other value, and nothing when the domain is unknown. The tenant layer cannot ask the
        platform (Standing Rule 3), so it uses the environment the platform and tenants share. Idempotent.
        """
        base = (os.environ.get('NC_BASE_DOMAIN') or '').strip().lower()
        db = self.env.cr.dbname
        params = self.env['ir.config_parameter'].sudo()
        if not base or params.get_param('web.base.url') != 'http://%s.localhost:8069' % db:
            return False
        loopback = base == 'localhost' or base.endswith('.localhost')      # same rule as ncollection.tenant
        url = '%s://%s.%s' % ('http' if loopback else 'https', db, base)
        params.set_param('web.base.url', url)
        return url

    @api.model
    def get_max_users(self):
        """Plan's max active internal users; 0 = unlimited."""
        config = self.sudo().get_config()
        return config.max_users if config else 0

    @api.model
    def get_config(self):
        """Return the singleton config record (empty recordset if absent)."""
        return self.search([], limit=1)

    @api.model
    def sync_from_platform(self, vals):
        """Single entry point for the platform config-sync channel (P2-T03).

        Called over json2/bearer by the dedicated, workspace.config-scoped
        service account. Whitelists the pushable fields (so even a compromised
        service account cannot write anything unexpected on this model), then
        updates the singleton — whose write() clears the tenant registry cache,
        so menu visibility + license enforcement recompute within the SLA.
        Returns a small status dict (json2-serialisable) for the caller to log.
        """
        if not isinstance(vals, dict):
            raise UserError(self.env._("sync_from_platform expects a dict of values."))
        # Separate the optional reseller brand keys from the licensing payload
        # up front so they don't trip the "non-whitelisted field" guard — but
        # only APPLY them at the end, after every validation has passed, so no
        # company row is written for a payload that then raises.
        vals = dict(vals)
        brand = {k: vals.pop(k) for k in list(vals) if k in _BRAND_APPLY_FIELDS}
        rate = {k: vals.pop(k) for k in list(vals) if k in _RATE_APPLY_FIELDS}
        system_identity = vals.pop(_SYSTEM_BRANDING_KEY, None)
        company_identity = vals.pop(_COMPANY_IDENTITY_KEY, None)
        login_content = vals.pop(_LOGIN_CONTENT_KEY, None)
        rejected = set(vals) - _SYNCABLE_FIELDS
        if rejected:
            raise UserError(self.env._(
                "Refusing to sync non-whitelisted field(s): %s", ', '.join(sorted(rejected))))
        config = self.get_config()
        if not config:
            # The singleton is created once by provisioning; the write-scoped
            # sync account cannot create it. Surface loudly so the platform logs
            # it and the reconcile/seed path repairs it.
            raise UserError(self.env._(
                "No workspace configuration exists to sync into (not provisioned?)."))
        config.write({k: vals[k] for k in vals})
        # Validation passed — now cascade any reseller branding (last, so a
        # rejected payload never leaves a written company row behind).
        if brand:
            self._nc_apply_pushed_branding(brand)
        if rate:
            self._nc_apply_pushed_rate(rate)
        if system_identity:
            self.env['ncollection.product.branding']._nc_apply_platform_identity(system_identity)
        if company_identity:
            self._nc_apply_company_identity(company_identity)
        if login_content:
            self.env['ncollection.product.branding']._nc_apply_login_content(login_content)
        return {'ok': True, 'plan_code': config.plan_code,
                'subscription_status': config.subscription_status,
                'required_crons': self._required_cron_health(),
                # Capability marker (#308). Its ABSENCE is what tells an
                # up-to-date platform not to send rate keys to a tenant running
                # older code -- which would fail this method's own whitelist
                # guard and take licensing sync down with it.
                'accepts_rate': True,
                # Same rule for the platform's System Branding (one dict under _SYSTEM_BRANDING_KEY).
                'accepts_system_branding': True,
                'accepts_login_content': True,
                # its later fields: the tagline and the icon of each point
                'accepts_login_details': True}

    @api.model
    def _nc_apply_pushed_rate(self, rate):
        """Write a dated EUR rate derived from THIS tenant's own USD row (#308).

        The platform pushes ECB's raw ``USD per EUR`` and nothing else. Odoo
        stores ``rate`` as *units of the foreign currency per 1 unit of the
        company currency*, so with the tenant's existing USD row::

            EUR per CC = (EUR per USD) x (USD per CC) = usd_row.rate / usd_per_eur

        which holds for any company currency that HAS a USD row -- AED here, but
        nothing in this method is UAE-specific. A company whose own currency is
        USD is the exception: Odoo keeps no row for a company's own currency, so
        it is skipped rather than derived. Fail-intact, not fail-wrong. That is deliberate: deriving from the tenant's
        own USD row means the CBUAE peg (``_AED_PER_USD``) stays in exactly one
        module instead of being duplicated platform-side, where a future
        re-peg would silently disagree with itself.

        A tenant with no USD row is skipped, not faked -- it has no peg to
        derive from, and inventing one would be exactly the "confidently wrong
        rate" that ARCHITECTURE_SECURITY §11 forbids.

        sudo() because the config-sync service account is scoped to
        workspace.config alone (1,1,0,0) and MUST stay that way; the privileged
        write belongs on this side of the channel, as it does for branding.

        Never raises: this rides a payload whose primary job is licensing, and
        a currency must never be able to fail a license push.
        """
        usd_per_eur = rate.get('ecb_usd_per_eur')
        try:
            # to_date RAISES on a malformed string -- and this method promises
            # never to raise, because it rides a payload whose real job is
            # licensing. Caught here rather than trusted: the platform is not
            # the only thing that can put a string in this field.
            rate_date = fields.Date.to_date(rate.get('ecb_rate_date'))
        except (TypeError, ValueError):
            rate_date = None
        if (not rate_date or not isinstance(usd_per_eur, (int, float))
                or isinstance(usd_per_eur, bool)
                or not (_RATE_MIN < usd_per_eur < _RATE_MAX)
                or rate_date > fields.Date.today()):
            _logger.warning(
                "Ignoring unusable pushed rate: %r on %r",
                usd_per_eur, rate.get('ecb_rate_date'))
            return
        Currency = self.env['res.currency'].with_context(active_test=False)
        eur = Currency.search([('name', '=', 'EUR')], limit=1)
        usd = Currency.search([('name', '=', 'USD')], limit=1)
        if not eur or not usd:
            return
        Rate = self.env['res.currency.rate'].sudo()
        roots = {c.root_id.id for c in self.env['res.company'].sudo().search([])}
        for root_id in roots:
            scope = [('company_id', 'in', (False, root_id))]
            usd_row = Rate.search(
                scope + [('currency_id', '=', usd.id),
                         ('name', '<=', rate_date)],
                order='name desc', limit=1)
            if not usd_row or not usd_row.rate:
                continue  # no peg to derive from -- skip, never invent
            if Rate.search_count(scope + [('currency_id', '=', eur.id),
                                          ('name', '=', rate_date)]):
                continue  # already applied for this date; idempotent
            try:
                with self.env.cr.savepoint():
                    Rate.create({
                        'currency_id': eur.id,
                        'company_id': root_id,
                        'name': rate_date,
                        'rate': usd_row.rate / usd_per_eur,
                    })
            except Exception:  # noqa: BLE001 - never fail a licensing push
                _logger.warning(
                    "Could not write the pushed EUR rate for company %s",
                    root_id, exc_info=True)

    @api.model
    def _required_cron_health(self):
        """Self-report on the crons the platform requires (#262).

        Rides the config-sync RESPONSE rather than adding an endpoint or a
        second nightly fleet pass: the reconcile already visits every ready
        tenant, and a tenant reporting on ITSELF keeps Rule 3 intact — the
        platform never queries a tenant model.

        Shape: ``{xml_id: {'installed': bool, 'active': bool}}``.
        ``installed=False`` means the owning module is absent, which is a
        legitimate state for a tenant provisioned before the module existed
        (#218) — the platform must not treat it as a fault. Never raises: a
        health probe that can break a config push would be worse than the gap
        it reports.
        """
        # Overridable from context so a test can force the unresolvable case
        # without depending on which modules happen to be installed on the
        # database it runs against.
        xml_ids = self.env.context.get('_nc_required_crons') or REQUIRED_CRON_XMLIDS
        report = {}
        for xml_id in xml_ids:
            try:
                cron = self.env.ref(xml_id, raise_if_not_found=False)
                if not cron:
                    report[xml_id] = {'installed': False, 'active': False}
                else:
                    report[xml_id] = {'installed': True,
                                      'active': bool(cron.sudo().active)}
            except Exception:  # pragma: no cover - defensive
                _logger.exception(
                    "Could not read required cron %s for the health report.",
                    xml_id)
                report[xml_id] = {'installed': False, 'active': False,
                                  'error': True}
        return report

    def _nc_apply_pushed_branding(self, brand):
        """Apply a platform-pushed reseller brand onto the tenant company (P10-T09).

        Override-if-default only: a brand value overwrites a company field solely
        when that field still holds its NCollection default (or is empty), so a
        tenant that has set its own colours keeps them across reconcile pushes.
        The write goes through res.company's ORM, so nc_* hex validation still
        rejects any malformed pushed colour (CSS-injection guard, Rule 4/7).
        sudo() is deliberate: the config-sync service account is workspace.config-
        scoped, but this cascade is platform-initiated and already trusted, same
        as the licensing write above.
        """
        company = self.env.company
        if not company:
            return
        Company = self.env['res.company']
        targets = list(_BRAND_APPLY_FIELDS.values())
        # Only fields branding actually declares (guards against a partial
        # install where ncollection_branding's fields are absent).
        targets = [t for t in targets if t in Company._fields]
        if not targets:
            return
        defaults = Company.default_get(targets)
        to_write = {}
        for key, target in _BRAND_APPLY_FIELDS.items():
            value = brand.get(key)
            if not value or target not in targets:
                continue
            current = company[target]
            if not current or current == defaults.get(target):
                to_write[target] = value
        if to_write:
            company.sudo().write(to_write)

    @api.model
    def _nc_apply_company_identity(self, identity):
        """Write the platform's contact details for this company where it holds a placeholder or nothing; a
        placeholder the platform has no value for is cleared (it was never the company's). What the Owner entered is
        kept. Returns the field names written."""
        if not isinstance(identity, dict) or set(identity) - set(_COMPANY_IDENTITY_FIELDS):
            raise UserError(self.env._("The company details pushed by the platform are not valid."))
        company = self.env.company
        if not company:
            return []
        to_write = {}
        for fname, value in identity.items():
            value = (value or '').strip()
            current = (company[fname] or '').strip()
            replaceable = not current or current in _COMPANY_PLACEHOLDERS.get(fname, ())
            if replaceable and current != value:
                to_write[fname] = value or False
        if to_write:
            company.sudo().write(to_write)
        self._nc_clear_placeholder_mail_sender()
        return sorted(to_write)

    @api.model
    def _nc_clear_placeholder_mail_sender(self):
        """Drop the shipped placeholder sender (``_PLACEHOLDER_MAIL_PARAMS``); returns the keys removed."""
        params = self.env['ir.config_parameter'].sudo()
        stale = params.search([('key', 'in', list(_PLACEHOLDER_MAIL_PARAMS))]).filtered(
            lambda param: param.value == _PLACEHOLDER_MAIL_PARAMS[param.key])
        keys = sorted(stale.mapped('key'))
        stale.unlink()
        return keys

    def get_allowed_module_list(self):
        """Parse allowed_module_names into a clean, de-duplicated list.

        Same semantics as ncollection.subscription.plan (P1-T07):
        whitespace stripped, empties dropped, order preserved, dupes removed.
        """
        self.ensure_one()
        if not self.allowed_module_names:
            return []
        seen = set()
        result = []
        for raw in self.allowed_module_names.split(','):
            name = raw.strip()
            if name and name not in seen:
                seen.add(name)
                result.append(name)
        return result
