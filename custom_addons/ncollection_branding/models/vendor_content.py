# -*- coding: utf-8 -*-
"""Vendor wording in MODULE-AUTHORED data that cannot be inherited: mail templates and the empty-state help of actions.

Mail templates and `ir.actions.act_window.help` are stored records (mostly `noupdate`), so a view inheritance cannot
reach them. The system name they should show is the one in System Branding. This applies a short, explicit list of
replacements to the records that a MODULE shipped (never to a user's own template or text), is idempotent (a second run
changes nothing), and runs when the module is installed or upgraded and when the registry loads, so a module installed
later is covered too. It does not touch technical content (URLs of the application, model names, tokens).
"""
import base64
import logging
import re

from odoo import api, models

from .product_branding import DEFAULT_NAME, DEFAULT_SHORT_NAME

_logger = logging.getLogger(__name__)

_BRAND_EMAIL = "{{ object.env['ncollection.product.branding'].nc_brand()['name'] }}"
_BRAND_QWEB = '<t t-out="object.env[\'ncollection.product.branding\'].nc_brand()[\'name\']"/>'

_ANCHOR = r'<a\b[^>]*href\s*=\s*["\'][^"\']*odoo\.com[^"\']*["\'][^>]*>.*?</a>\s*'
# (pattern, replacement, flags): applied to the body (and subject) of module-shipped mail templates
MAIL_RULES = (
    # the credit line: "Powered by <a href=odoo.com>Odoo</a>"  ->  "Powered by <product>"
    (r'(Powered by\s*)' + _ANCHOR, r'\1' + _BRAND_QWEB, re.S | re.I),
    # the vendor logo image in the e-invoice e-mails -> the product name
    (r'<img[^>]*alt="Odoo"[^>]*src="/web/static/img/logo[^"]*"[^>]*/?>',
     '<span style="font-weight: bold; color: #ffffff;">' + _BRAND_QWEB + '</span>', re.S),
    # the invitation e-mail
    (r'<span style="font-size: 10px;">Welcome to Odoo</span>',
     '<span style="font-size: 10px;">Welcome to ' + _BRAND_QWEB + '</span>', 0),
    (r'to connect on Odoo\.', 'to connect on ' + _BRAND_QWEB + '.', 0),
    (r'Your Odoo domain is:', 'Your domain is:', 0),
    (r'Never heard of Odoo\?.*?productivity\.\s*(<br\s*/?>\s*){0,2}', '', re.S),
    (r'Have a look at the\s*' + _ANCHOR + r'to discover the tool\.\s*(<br\s*/?>\s*){0,2}', '', re.S),
    (r'Enjoy Odoo!', 'Enjoy!', 0),
    # the calendar e-mails name the built-in video call "Odoo Discuss": it is this system's Discuss
    (r'>Odoo Discuss<', '>Discuss<', 0),
    # Requirement 02: this product's OWN templates (workspace ready, checkout verification...) named the vendor's
    # product ("your NCollection workspace", "Thanks for choosing NCollection"): the system's configured name instead.
    # Capitalised word only - URLs, e-mail addresses and model names are lower-case and never touched.
    (r'\bNCollection\b(?:\s+ERP\b)?', _BRAND_QWEB, 0),
)
SUBJECT_RULES = (
    (r'invites you to connect to Odoo', 'invites you to connect to ' + _BRAND_EMAIL, 0),
    (r'on your Odoo account', 'on your ' + _BRAND_EMAIL + ' account', 0),
    # this product's own subscription e-mails (ncollection_billing) said "Your NCollection trial / subscription ..."
    (r'\bNCollection\b', _BRAND_EMAIL, 0),
)
# the empty-state text of the lists: the vendor's "sample" / documentation buttons are removed
HELP_RULES = (
    (r'<a\b[^>]*href\s*=\s*["\'][^"\']*odoo\.com[^"\']*["\'][^>]*>.*?</a>\s*', '', re.S | re.I),
)


# the vendor's purples in the e-mails it ships: (what they paint, the system colour that replaces them)
VENDOR_COLORS = {'#714B67': 'primary_color', '#875A7B': 'primary_color', '#9E588B': 'primary_color',
                 '#8a6381': 'secondary_color', '#9b77a3': 'secondary_color', '#bfa8c2': 'secondary_color'}
_VENDOR_COLOR_RE = re.compile('|'.join(VENDOR_COLORS), re.I)


def _recolor(text, brand):
    colors = {code.lower(): brand[key] for code, key in VENDOR_COLORS.items()}
    return _VENDOR_COLOR_RE.sub(lambda match: colors[match.group().lower()], text)


def _apply(rules, text):
    for pattern, replacement, flags in rules:
        text = re.sub(pattern, replacement, text, flags=flags)
    return text


class NcVendorContent(models.AbstractModel):
    _name = 'ncollection.vendor.content'
    _description = 'Vendor wording in module-authored data'

    @api.model
    def _nc_module_records(self, model):
        """Records of `model` that a module shipped (they have an external id other than an export)."""
        data = self.env['ir.model.data'].sudo().search(
            [('model', '=', model), ('module', 'not in', ('__export__', '__import__'))])
        return self.env[model].sudo().browse(data.mapped('res_id')).exists()

    @api.model
    def _nc_write(self, record, vals):
        """Write one record; during a partial registry load (an action whose model is not loaded yet) skip it - the
        registry-load hook below finishes the job once every model exists."""
        try:
            with self.env.cr.savepoint():
                record.write(vals)
        except KeyError:
            return 0
        except Exception:                                  # noqa: BLE001 - one record never stops the rest
            _logger.warning("Could not apply the product wording to %s", record, exc_info=True)
            return 0
        return 1

    @api.model
    def _nc_bot_name(self, short_name):
        return '%s Bot' % short_name

    @api.model
    def _nc_identity(self):
        """Requirement 02: the identity system-generated messages speak in, by context.

        * System Branding configured (the platform's identity pushed to the tenant, or set on the platform itself):
          that name and its images;
        * System Branding still the SHIPPED default (never configured - nothing was pushed): the workspace's own
          company (its name and logo), never the vendor's product name or mark.
        Returns ``{'name', 'short_name', 'logo'}`` (logo: base64 or False = use the system icon)."""
        brand = self.env['ncollection.product.branding'].nc_brand()
        if brand['name'] != DEFAULT_NAME or brand['short_name'] != DEFAULT_SHORT_NAME:
            return {'name': brand['name'], 'short_name': brand['short_name'], 'logo': False}
        company = self.env['res.company'].sudo().search([('parent_id', '=', False)], order='id', limit=1)
        if not company or not company.name:
            return {'name': brand['name'], 'short_name': brand['short_name'], 'logo': False}
        return {'name': company.name, 'short_name': company.name, 'logo': company.logo or False}

    @api.model
    def _nc_replaceable_bot_names(self, old_short_name=None):
        """Names the system user may carry that THIS code gave it (the vendor's, the shipped product's, a previous
        product name): only those are ever replaced, never a name an administrator chose."""
        # 'My Company' is Odoo's own name for a new company: a bot named after it was never anyone's choice
        names = {'OdooBot', self._nc_bot_name(DEFAULT_SHORT_NAME), self._nc_bot_name('My Company')}
        company = self.env['res.company'].sudo().search([('parent_id', '=', False)], order='id', limit=1)
        if company.name:
            names.add(self._nc_bot_name(company.name))   # the identity used before System Branding was configured
        if old_short_name:
            names.add(self._nc_bot_name(old_short_name))
        return names

    @api.model
    def _nc_sync_bot(self, old_short_name=None):
        """The system user that signs automatic messages is named after the system identity (see _nc_identity), not
        the vendor. It is renamed only while it still carries a name this code gave it, never a name an administrator
        chose."""
        partner = self.env.ref('base.partner_root', raise_if_not_found=False)
        if not partner:
            return 0
        target = self._nc_bot_name(self._nc_identity()['short_name'])
        current = partner.sudo().name
        # a name carrying the vendor's product name is never a tenant's own choice (Requirement 02)
        vendor = bool(re.search(r'\bNCollection\b', current or '')) and DEFAULT_SHORT_NAME not in target
        if current != target and (current in self._nc_replaceable_bot_names(old_short_name) or vendor):
            return self._nc_write(partner.sudo(), {'name': target, 'image_1920': self._nc_bot_avatar()})
        return 0

    @api.model
    def _nc_bot_avatar(self):
        """The system user's picture: the system's app icon (System Branding), or the workspace company's logo while
        System Branding was never configured - never the vendor's robot or the shipped product mark."""
        logo = self._nc_identity()['logo']
        if logo:
            return logo
        return base64.b64encode(self.env['ncollection.product.branding'].sudo()._nc_app_icon(512))

    @api.model
    def _nc_sync_bot_avatar(self):
        """After the system's images change: the bot that still carries the system's name gets the new icon."""
        partner = self.env.ref('base.partner_root', raise_if_not_found=False)
        if partner and partner.sudo().name == self._nc_bot_name(self._nc_identity()['short_name']):
            return self._nc_write(partner.sudo(), {'image_1920': self._nc_bot_avatar()})
        return 0

    @api.model
    def _nc_unbrand(self):
        changed = self._nc_sync_bot()
        colors = self.env['ncollection.product.branding'].nc_brand()
        brand = colors['name']
        for model in ('res.groups', 'digest.digest'):
            if model not in self.env:
                continue
            for record in self._nc_module_records(model):
                if 'Odoo' in brand or not re.search(r'\bOdoo\b', record.name or ''):
                    continue            # nothing to replace, or the product name itself says it: never grow a name
                changed += self._nc_write(record, {'name': re.sub(r'\bOdoo\b', lambda _m: brand, record.name)})
        # R17.7: a shipped digest never keeps the PRODUCT's default name once the system is branded otherwise (an
        # Atlas Core tenant read "Your NCollection ERP Periodic Digest"). Only shipped digests and only the default
        # product name: a digest an administrator created or renamed to something else is never touched.
        if 'digest.digest' in self.env and brand not in (DEFAULT_NAME, DEFAULT_SHORT_NAME):
            product = re.compile(r'\b%s(?: ERP)?\b' % re.escape(DEFAULT_SHORT_NAME))
            for record in self._nc_module_records('digest.digest'):
                name = record.name or ''
                if brand in name or not product.search(name):
                    continue
                changed += self._nc_write(record, {'name': product.sub(lambda _m: brand, name)})
        # R17: the same names TRANSLATED (Arabic read "موجزك الدوري من أودو" - "from Odoo"): each installed language
        # gets the vendor word, in Latin or Arabic script, replaced by the system name. Shipped digests only.
        if 'digest.digest' in self.env and 'Odoo' not in brand and 'أودو' not in brand:
            vendor = re.compile(r'\bOdoo\b|أودو')
            for record in self._nc_module_records('digest.digest'):
                for code, _name in self.env['res.lang'].get_installed():
                    localized = record.with_context(lang=code)
                    name = localized.name or ''
                    if vendor.search(name):
                        changed += self._nc_write(localized, {'name': vendor.sub(lambda _m: brand, name)})
        for template in self._nc_module_records('mail.template'):
            vals = {}
            body = template.body_html or ''
            if body and (re.search(r'odoo|\bNCollection\b', body, re.I) or _VENDOR_COLOR_RE.search(body)):
                new = _recolor(_apply(MAIL_RULES, body), colors)
                if new != body:
                    vals['body_html'] = new
            subject = template.subject or ''
            if subject and re.search(r'\b(Odoo|NCollection)\b', subject):
                new = _apply(SUBJECT_RULES, subject)
                if new != subject:
                    vals['subject'] = new
            if vals:
                changed += self._nc_write(template, vals)
            # a translated subject (e.g. Arabic) carries the same name: each installed language gets the same rules
            for code, _name in self.env['res.lang'].get_installed():
                localized = template.with_context(lang=code)
                text = localized.subject or ''
                if text and re.search(r'\b(Odoo|NCollection)\b', text):
                    new = _apply(SUBJECT_RULES, text)
                    if new != text:
                        changed += self._nc_write(localized, {'subject': new})
        for action in self._nc_module_records('ir.actions.act_window'):
            help_text = action.help or ''
            if 'odoo.com' in help_text:
                new = _apply(HELP_RULES, help_text)
                if new != help_text:
                    changed += self._nc_write(action, {'help': new})
        return changed

    def _register_hook(self):
        super()._register_hook()
        # While this module is being installed the data file runs the same rules at the right moment, and its table may
        # not exist yet: the hook is for registries of databases that already have it.
        self.env.cr.execute("SELECT to_regclass('ncollection_product_branding')")
        if not self.env.cr.fetchone()[0]:
            return
        try:
            with self.env.cr.savepoint():
                self._nc_unbrand()
        except Exception as error:                         # noqa: BLE001 - never stop a registry from loading
            # one line, no traceback: an unreadable log line is not worth failing a setup that checks logs for them
            _logger.warning("Could not apply the product wording to module-authored data: %s", error)
