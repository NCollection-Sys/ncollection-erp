# -*- coding: utf-8 -*-
"""Social media profiles on contacts (people and companies).

Stored value: either a full ``https://`` / ``http://`` profile link, or a bare profile handle (``@`` dropped). The
clickable link is derived (``nc_*_url``) and is always ``https://<the platform>/...`` or the stored http(s) link:
no other scheme can reach the page. A value that would be a spreadsheet formula, contains spaces or markup, or names
another scheme (``javascript:``, ``data:``...) is refused.
"""
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError

# field: (label, base URL of a handle)
SOCIAL = {
    'nc_linkedin': ('LinkedIn', 'https://www.linkedin.com/in/'),
    'nc_facebook': ('Facebook', 'https://www.facebook.com/'),
    'nc_instagram': ('Instagram', 'https://www.instagram.com/'),
    'nc_x': ('X (Twitter)', 'https://x.com/'),
}
HANDLE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$')
URL = re.compile(r'^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~:/?#@!$&\'()*+,;=%-]*)?$')
DOMAIN_LIKE = re.compile(r'^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+/')


def normalize_social(value):
    """The value to store, or raise ValueError. Empty -> False."""
    if not value:
        return False
    value = str(value).strip()
    if not value:
        return False
    if '://' in value:
        if not value.lower().startswith(('https://', 'http://')):
            raise ValueError('scheme')
        if not URL.fullmatch(value):
            raise ValueError('url')
        return value
    if DOMAIN_LIKE.match(value):                      # "linkedin.com/in/someone": a link without its scheme
        value = 'https://' + value
        if not URL.fullmatch(value):
            raise ValueError('url')
        return value
    value = value.lstrip('@')                         # "@someone" -> "someone" (never a formula-leading "@")
    if not HANDLE.fullmatch(value):
        raise ValueError('handle')
    return value


def social_url(field, value):
    if not value:
        return False
    if value.lower().startswith(('https://', 'http://')):
        return value
    return SOCIAL[field][1] + value


class ResPartner(models.Model):
    _inherit = 'res.partner'

    nc_linkedin = fields.Char(string='LinkedIn', help="Profile link or handle.")
    nc_facebook = fields.Char(string='Facebook', help="Profile link or handle.")
    nc_instagram = fields.Char(string='Instagram', help="Profile link or handle.")
    nc_x = fields.Char(string='X (Twitter)', help="Profile link or handle.")
    nc_linkedin_url = fields.Char(string='LinkedIn Link', compute='_compute_nc_social_urls')
    nc_facebook_url = fields.Char(string='Facebook Link', compute='_compute_nc_social_urls')
    nc_instagram_url = fields.Char(string='Instagram Link', compute='_compute_nc_social_urls')
    nc_x_url = fields.Char(string='X (Twitter) Link', compute='_compute_nc_social_urls')
    nc_has_social = fields.Boolean(string='Has a Social Profile', compute='_compute_nc_social_urls',
                                   search='_search_nc_has_social')

    @api.depends(*SOCIAL)
    def _compute_nc_social_urls(self):
        for partner in self:
            any_ = False
            for field in SOCIAL:
                partner[field + '_url'] = social_url(field, partner[field])
                any_ = any_ or bool(partner[field])
            partner.nc_has_social = any_

    def _search_nc_has_social(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise ValidationError(self.env._("Unsupported search on social profiles."))
        has = ['|', '|', '|'] + [(field, '!=', False) for field in SOCIAL]
        positive = (operator == '=') == value
        return has if positive else ['&', '&', '&'] + [(field, '=', False) for field in SOCIAL]

    @api.model
    def _nc_normalize_social_vals(self, vals):
        for field, (label, _base) in SOCIAL.items():
            if field in vals:
                try:
                    vals[field] = normalize_social(vals[field])
                except ValueError:
                    raise ValidationError(self.env._(
                        "%(field)s: enter a profile link starting with https:// or a profile name "
                        "(letters, digits, . _ - /).", field=self.env._(label))) from None
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._nc_normalize_social_vals(dict(vals)) for vals in vals_list])

    def write(self, vals):
        return super().write(self._nc_normalize_social_vals(dict(vals)))

    @api.model
    def get_import_templates(self):
        # the same workbook as Odoo's, with LinkedIn, Facebook, Instagram and X right after Website
        return [{
            'label': self.env._('Import Template for Contacts'),
            'template': '/ncollection_contacts/static/xls/contacts_import_template.xlsx',
        }]
