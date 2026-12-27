# -*- coding: utf-8 -*-
"""Social media profiles on contacts (people and companies).

Stored value: either a full ``https://`` / ``http://`` profile link, or a bare profile handle (``@`` dropped). The
clickable link is derived (``nc_*_url``) and is always ``https://<the platform>/...`` or the stored http(s) link:
no other scheme can reach the page. A value that would be a spreadsheet formula, contains spaces or markup, or names
another scheme (``javascript:``, ``data:``...) is refused.
"""
import re
import unicodedata

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

# field: (label, base URL of a handle)
SOCIAL = {
    'nc_linkedin': ('LinkedIn', 'https://www.linkedin.com/in/'),
    'nc_facebook': ('Facebook', 'https://www.facebook.com/'),
    'nc_instagram': ('Instagram', 'https://www.instagram.com/'),
    'nc_x': ('X (Twitter)', 'https://x.com/'),
    'nc_tiktok': ('TikTok', 'https://www.tiktok.com/@'),
}
# records Odoo deletes WITH a contact (ondelete='cascade') that are business data: their presence refuses the delete
CASCADE_PROTECTED = ('res.partner.bank', 'product.supplierinfo', 'account.analytic.distribution.model')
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


WA_STRIP = re.compile(r'[\s()\[\]{}.\-/]+')
WA_VALID = re.compile(r'^\+?[0-9]{5,17}$')
# "+44 (0)20 ...": the bracketed 0 is dialled only inside the country (Italy, +39, is the one that keeps it)
TRUNK_ZERO = re.compile(r'^((?:\+|00)(?!39)[0-9]{1,3})\(0\)')


def plain_number_text(value):
    """The text of a number cell without what a copy from a web page or a chat leaves in it: invisible marks (text
    direction, zero width), full-width characters, typographic dashes, Arabic digits."""
    out = []
    for char in unicodedata.normalize('NFKC', str(value)):
        category = unicodedata.category(char)
        if category == 'Cf':
            continue
        if category == 'Nd':
            char = str(unicodedata.decimal(char))
        elif category == 'Pd' or char == '\u2212':
            char = '-'
        out.append(char)
    return ''.join(out).strip()


def normalize_whatsapp(value):
    """The WhatsApp number to store, exactly as written apart from spacing/punctuation, or raise ValueError.

    Kept as TEXT so a leading 0 or + is never lost; nothing is re-interpreted into another country. A spreadsheet
    float ("971501234567.0") loses only its ".0". Empty -> False."""
    if value is None or value is False:
        return False
    text = plain_number_text(value)
    if not text:
        return False
    if re.fullmatch(r'[0-9]+\.0+', text):
        text = text.split('.')[0]
    text = TRUNK_ZERO.sub(r'\1', re.sub(r'\s+', '', text))
    text = WA_STRIP.sub('', text)
    if text.startswith('00'):
        text = '+' + text[2:]
    if not WA_VALID.fullmatch(text):
        raise ValueError('whatsapp')
    return text


def clean_import_phone(value):
    """A Phone cell of an imported sheet, as + and digits. Phone is free text in Odoo, so a cell that is not one
    plain number (two numbers, an extension, a word) is never refused or guessed: it is kept as written."""
    if not value:
        return value
    text = plain_number_text(value)
    if '/' in text:                                    # "04 111 1111 / 04 222 2222" must not become one number
        return text
    try:
        return normalize_whatsapp(text)
    except ValueError:
        return text


def whatsapp_url(value):
    """https://wa.me/<international digits> for an international number (+...), else False: a local number has no
    country code and is never guessed into one."""
    if not value or not value.startswith('+'):
        return False
    return 'https://wa.me/' + value[1:]


class ResPartner(models.Model):
    _inherit = 'res.partner'

    nc_linkedin = fields.Char(string='LinkedIn', help="Profile link or handle.")
    nc_facebook = fields.Char(string='Facebook', help="Profile link or handle.")
    nc_instagram = fields.Char(string='Instagram', help="Profile link or handle.")
    nc_x = fields.Char(string='X (Twitter)', help="Profile link or handle.")
    nc_tiktok = fields.Char(string='TikTok', help="Profile link or handle.")
    nc_whatsapp = fields.Char(
        string="WhatsApp", index="btree_not_null",
        help="WhatsApp number, separate from Phone and Mobile. International form (+971...) gives a WhatsApp link; "
             "a leading 0 is kept.")
    nc_whatsapp_url = fields.Char(string="WhatsApp Link", compute="_compute_nc_whatsapp_url")
    nc_linkedin_url = fields.Char(string='LinkedIn Link', compute='_compute_nc_social_urls')
    nc_facebook_url = fields.Char(string='Facebook Link', compute='_compute_nc_social_urls')
    nc_instagram_url = fields.Char(string='Instagram Link', compute='_compute_nc_social_urls')
    nc_x_url = fields.Char(string='X (Twitter) Link', compute='_compute_nc_social_urls')
    nc_tiktok_url = fields.Char(string='TikTok Link', compute='_compute_nc_social_urls')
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

    @api.depends("nc_whatsapp")
    def _compute_nc_whatsapp_url(self):
        for partner in self:
            partner.nc_whatsapp_url = whatsapp_url(partner.nc_whatsapp)

    def _search_nc_has_social(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            raise ValidationError(self.env._("Unsupported search on social profiles."))
        has = ['|'] * (len(SOCIAL) - 1) + [(field, '!=', False) for field in SOCIAL]
        positive = (operator == '=') == value
        return has if positive else ['&'] * (len(SOCIAL) - 1) + [(field, '=', False) for field in SOCIAL]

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
        if "nc_whatsapp" in vals:
            try:
                vals["nc_whatsapp"] = normalize_whatsapp(vals["nc_whatsapp"])
            except ValueError:
                raise ValidationError(self.env._(
                    "WhatsApp: enter a phone number (digits, optionally starting with + or 00), for example "
                    "+971501234567 or 0501234567. Got: %(value)s", value=vals["nc_whatsapp"])) from None
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._nc_normalize_social_vals(dict(vals)) for vals in vals_list])

    def write(self, vals):
        return super().write(self._nc_normalize_social_vals(dict(vals)))

    def _load_records(self, data_list, update=False):
        # the one step every imported row passes, before the same-e-mail matching decides create or update
        if self.env.context.get('import_file'):
            for data in data_list:
                if data['values'].get('phone'):
                    data['values']['phone'] = clean_import_phone(data['values']['phone'])
        return super()._load_records(data_list, update)

    @api.model
    def get_import_templates(self):
        # the same workbook as Odoo's, with LinkedIn, Facebook, Instagram and X right after Website
        return [{
            'label': self.env._('Import Template for Contacts'),
            'template': '/ncollection_contacts/static/xls/contacts_import_template.xlsx',
        }]

    # ------------------------------------------------------------------ deleting (Odoo's own ACL decides WHO)
    # A contact that any record still REQUIRES (a stored many2one to res.partner with ondelete='restrict': invoices,
    # journal items, payments, bank transactions, orders, users, companies, ...) is refused before the database would
    # refuse it, naming the kind of record and offering Archive. Nothing is forced, no foreign key is bypassed, no
    # linked record changes. The existence check counts as superuser (nothing returned), so a record of a company the
    # user cannot see still blocks. Runs after Odoo's own unlink ACL and record rules (company) in unlink().
    def _nc_delete_blockers(self):
        """Descriptions of the kinds of records that require one of these contacts (empty: deletable)."""
        blockers = set()
        if not self.ids:
            return blockers
        for model in self.env.values():
            if model._abstract or model._transient or not model._auto:
                continue
            for field in model._fields.values():
                if (field.type != 'many2one' or field.comodel_name != 'res.partner' or not field.store
                        or field.ondelete != 'restrict' or field.inherited):
                    continue
                if model._name == 'res.partner' and field.name == 'commercial_partner_id':
                    continue  # self-reference, recomputed by Odoo
                domain = [(field.name, 'in', self.ids)]
                if model._name == 'res.partner':
                    domain.append(('id', 'not in', self.ids))
                if model.sudo().with_context(active_test=False).search_count(domain, limit=1):
                    blockers.add(model._description or model._name)
        # set-null links that would silently detach accounting history: an invoice of a child contact (through its
        # commercial entity) or one delivered to this address
        if 'account.move' in self.env:
            Move = self.env['account.move'].sudo().with_context(active_test=False)
            if Move.search_count(['|', ('commercial_partner_id', 'in', self.ids),
                                  ('partner_shipping_id', 'in', self.ids)], limit=1):
                blockers.add(Move._description)
        # cascade links that would silently DESTROY business data with the contact (Odoo deletes them along):
        # bank accounts (archived ones too), supplier prices, analytic distribution models. Messaging plumbing
        # (followers, notifications, reactions) is not business data and still goes with the contact.
        for model_name in CASCADE_PROTECTED:
            if model_name in self.env:
                Model = self.env[model_name].sudo().with_context(active_test=False)
                if Model.search_count([('partner_id', 'in', self.ids)], limit=1):
                    blockers.add(Model._description or model_name)
        return blockers

    @api.ondelete(at_uninstall=False)
    def _nc_unlink_except_still_required(self):
        if self.env.su:
            return
        blockers = self._nc_delete_blockers()
        if blockers:
            raise UserError(self.env._(
                "These contacts cannot be deleted: they are still used by %(records)s. Records that keep "
                "accounting or historical links are never removed. Archive the contacts instead (Actions > "
                "Archive): they disappear from lists and choices, and their history stays intact.",
                records=', '.join(sorted(blockers)),
            ))
