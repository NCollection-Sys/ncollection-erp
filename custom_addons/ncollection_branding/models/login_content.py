# -*- coding: utf-8 -*-
"""N04: the sign-in page's promotional content, editable in System Branding.

The headline, the description and the feature points beside the sign-in form were template literals. They are now the
SYSTEM's content (System Branding, platform staff only), in English and Arabic, with points that can be added, edited,
deleted, reordered (handle) and shown / hidden. Nothing configured: the page keeps today's text (template defaults).

Plain text only: every value is rendered with ``t-out`` (escaped), so markup typed here is shown as text, never run;
control characters are refused and the lengths are bounded so the panel cannot be broken by a paragraph.

Platform-isolated: each platform database holds its own content; the platform pushes it to its tenants (config-sync,
key ``nc_login_content``) only to a tenant that advertised ``accepts_login_content``, so a tenant running older code is
never sent a key its whitelist would refuse.
"""
import re

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import ValidationError

MAX_POINTS = 8
_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]')
LIMITS = {'login_headline_en': 120, 'login_headline_ar': 120, 'login_description_en': 400,
          'login_description_ar': 400, 'login_tagline_en': 40, 'login_tagline_ar': 40}
# Later additions: sent only to a tenant that advertised accepts_login_details (older code refuses an unknown key).
DETAILS = ('login_tagline_en', 'login_tagline_ar')
DEFAULT_ICON = 'website'
# static/src/img/login/<key>.webp
ICONS = [('sales', 'Sales'), ('accounting', 'Accounting'), ('inventory', 'Inventory'), ('crm', 'Customers'),
         ('employees', 'Employees'), ('pos', 'Point of sale'), ('project', 'Projects'), ('einvoice', 'Invoices'),
         ('lock', 'Security'), ('website', 'Website')]


def _check_text(env, label, value, limit, multiline=False):
    if not value:
        return
    if _CONTROL.search(value) or (not multiline and '\n' in value):
        raise ValidationError(env._("%s contains characters that cannot be shown.", label))
    if len(value) > limit:
        raise ValidationError(env._("%(label)s is limited to %(limit)s characters.", label=label, limit=limit))


class LoginPoint(models.Model):
    _name = 'ncollection.login.point'
    _description = 'Sign-in page feature point'
    _order = 'sequence, id'

    brand_id = fields.Many2one('ncollection.product.branding', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    text_en = fields.Char(string='Point (English)', required=True)
    text_ar = fields.Char(string='Point (Arabic)')
    visible = fields.Boolean(string='Shown', default=True)
    icon = fields.Selection(ICONS, help="Empty: the website icon.")

    @api.constrains('text_en', 'text_ar')
    def _check_texts(self):
        for point in self:
            _check_text(self.env, self.env._("A point"), point.text_en, 80)
            _check_text(self.env, self.env._("A point"), point.text_ar, 80)

    @api.constrains('brand_id')
    def _check_count(self):
        for brand in self.brand_id:
            if len(brand.login_point_ids) > MAX_POINTS:
                raise ValidationError(self.env._("The sign-in page shows at most %s points.", MAX_POINTS))

    @api.model_create_multi
    def create(self, vals_list):
        self.env['ncollection.product.branding']._nc_require_manager()
        return super().create(vals_list)

    def write(self, vals):
        self.env['ncollection.product.branding']._nc_require_manager()
        return super().write(vals)

    def unlink(self):
        self.env['ncollection.product.branding']._nc_require_manager()
        return super().unlink()


class ProductBrandingLoginContent(models.Model):
    _inherit = 'ncollection.product.branding'

    login_headline_en = fields.Char(string='Headline (English)')
    login_headline_ar = fields.Char(string='Headline (Arabic)')
    login_description_en = fields.Text(string='Description (English)')
    login_description_ar = fields.Text(string='Description (Arabic)')
    login_tagline_en = fields.Char(string='Tagline (English)',
                                   help="A few words under the system name, e.g. Cloud ERP.")
    login_tagline_ar = fields.Char(string='Tagline (Arabic)')
    login_point_ids = fields.One2many('ncollection.login.point', 'brand_id', string='Feature points')

    @api.constrains(*LIMITS)
    def _check_login_texts(self):
        for record in self:
            for fname, limit in LIMITS.items():
                _check_text(self.env, record._fields[fname].string, record[fname], limit,
                            multiline=fname.startswith('login_description'))

    # ------------------------------------------------------------------ what the sign-in page reads
    @api.model
    def _nc_login_content(self, lang=None):
        """What the page shows (``tagline``, ``headline``, ``description``, ``points``, ``features``,
        ``custom_points``) in Arabic for an Arabic ``lang``, else English.
        A missing Arabic value falls back to the English one; empty values mean 'the template's default'."""
        record = self.sudo().search([], limit=1)
        arabic = (lang or self.env.lang or '').startswith('ar')

        def pick(en, ar):
            return ((ar if arabic else '') or en or '').strip()
        if not record:
            return {'tagline': '', 'headline': '', 'description': '', 'points': [], 'features': [],
                    'custom_points': False}
        features = [{'text': pick(p.text_en, p.text_ar), 'icon': p.icon or DEFAULT_ICON}
                    for p in record.login_point_ids if p.visible]
        return {
            'tagline': pick(record.login_tagline_en, record.login_tagline_ar),
            'headline': pick(record.login_headline_en, record.login_headline_ar),
            'description': pick(record.login_description_en, record.login_description_ar),
            'points': [feature['text'] for feature in features],
            'features': features,
            'custom_points': bool(record.login_point_ids),
        }

    def action_preview_login(self):
        self._nc_require_manager()
        return {'type': 'ir.actions.act_url', 'url': '/web/login?nc_preview=1', 'target': 'new'}

    # ------------------------------------------------------------------ platform -> tenant (config-sync)
    @api.model
    def _nc_login_payload(self, details=False):
        """What the platform sends. ``details``: the tenant also takes the tagline and the icon of each point."""
        record = self.sudo().search([], limit=1)
        if not record:
            return {}
        payload = {fname: record[fname] or False for fname in LIMITS if details or fname not in DETAILS}
        payload['points'] = [[p.text_en, p.text_ar or False, p.visible] + ([p.icon or False] if details else [])
                             for p in record.login_point_ids]
        return payload

    @api.model
    def _nc_apply_login_content(self, payload):
        """Apply the platform's sign-in content in a TENANT (validated like the form; only what differs)."""
        if not isinstance(payload, dict) or set(payload) - set(LIMITS) - {'points'}:
            raise ValidationError(self.env._("The sign-in content pushed by the platform is not valid."))
        points = payload.get('points') or []
        if not isinstance(points, list) or len(points) > MAX_POINTS or not all(
                isinstance(p, list) and len(p) in (3, 4) and isinstance(p[0], str) and isinstance(p[2], bool)
                and (p[1] is False or isinstance(p[1], str))
                and (len(p) == 3 or p[3] is False or p[3] in dict(ICONS)) for p in points):
            raise ValidationError(self.env._("The sign-in content pushed by the platform is not valid."))
        record = self.with_user(SUPERUSER_ID)._nc_record()
        # a platform running earlier code does not name the later fields: what is stored stays
        changes = {fname: payload.get(fname) or False for fname in LIMITS
                   if (fname not in DETAILS or fname in payload)
                   and (payload.get(fname) or False) != (record[fname] or False)}
        current = [[p.text_en, p.text_ar or False, p.visible, p.icon or False] for p in record.login_point_ids]
        points = [list(p) if len(p) == 4 else [*p, False] for p in points]
        if current != points:
            changes['login_point_ids'] = [(5, 0, 0)] + [
                (0, 0, {'sequence': index, 'text_en': en, 'text_ar': ar, 'visible': shown, 'icon': icon})
                for index, (en, ar, shown, icon) in enumerate(points)]
        if changes:
            record.write(changes)
        return sorted(changes)
