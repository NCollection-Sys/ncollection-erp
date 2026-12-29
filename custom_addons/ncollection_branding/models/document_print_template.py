# -*- coding: utf-8 -*-
"""Print Templates: how each kind of printed document LOOKS, set by an administrator, read by the one print pipeline.

Every printable document already has a ``ncollection.document.type`` record (shipped as data by the module that prints
it: invoices, bills, credit notes, receipts, quotations, orders, statements...). That record now also carries its
template: title, header and footer text, logo, colours, typography, page (size, orientation, margins, numbering),
which sections and columns print, and the language / direction behaviour. Nothing here renders: the NCollection
document layout (views/report_layout_templates.xml, ``external_layout_nc``) asks ``_nc_print_options(record)`` for the
options of the document it is printing, and ``ir.actions.report.get_paperformat`` asks for its page. Preview, View and
Print are the same ``_render_qweb_pdf`` call, so one setting reaches all three. A new kind of document plugs in by
shipping a document type record for its report; nothing else.

Who may change it: the same rule as the paper format and the stamps (``_nc_check_print_settings_allowed``).
"""
import ast
import base64
import io
import re

from PIL import Image

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html2plaintext

_HEX = re.compile(r'^#[0-9A-Fa-f]{6}$')
_PAGE_FIELDS = ('nc_paper_size', 'nc_orientation', 'nc_margin_top', 'nc_margin_bottom', 'nc_margin_left',
                'nc_margin_right')
# Font stacks the PDF engine has (wkhtmltopdf in the server image), never a free-text CSS value.
FONT_STACKS = {
    'default': "",
    'sans': "'DejaVu Sans', Arial, sans-serif",
    'serif': "'DejaVu Serif', Georgia, serif",
    'mono': "'DejaVu Sans Mono', monospace",
}
# Column switch -> the cells Odoo's own document templates name (invoice, sale and purchase use the same names).
COLUMNS = {
    # invoices, then the cells of quotations / orders / RFQs (REQ-006 C4)
    'nc_show_quantity': ('th_quantity', 'td_quantity', 'td_product_quantity', 'td_section_group_quantity'),
    'nc_show_unit_price': ('th_priceunit', 'td_priceunit', 'td_price_unit', 'th_price_unit', 'td_product_priceunit',
                           'td_section_group_priceunit'),
    'nc_show_discount': ('th_discount', 'td_discount', 'td_product_discount', 'td_section_group_discount'),
    'nc_show_taxes': ('th_taxes', 'td_taxes', 'td_product_taxes', 'td_section_group_taxes'),
    # R03 (release twelve): the product's picture as its own column (ncollection_account_invoice_layout prints it)
    'nc_show_product_image': ('th_nc_product_image', 'td_nc_product_image'),
}
# R03: the image cell's box in millimetres; the picture is scaled INTO it (never stretched)
IMAGE_SIZE_DEFAULT = (30.0, 20.0)
IMAGE_SIZE_LIMITS = (5.0, 80.0)


def _luminance(rgb):
    parts = [c / 255.0 for c in rgb]
    parts = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]


def deep_color(accent):
    """The fill of the Modern layout: the system's own petrol for its default colour, else the company's colour
    darkened just enough for white text to read on it (contrast 5.5 : 1)."""
    if accent.upper() in ('#0D7FA5', '#0A5878'):
        return '#0A5878'
    rgb = [int(accent[i:i + 2], 16) for i in (1, 3, 5)]
    while 1.05 / (_luminance(rgb) + 0.05) < 5.5:
        rgb = [int(c * 0.93) for c in rgb]
    return '#%02X%02X%02X' % tuple(rgb)


def is_wide(image):
    """A logo clearly wider than it is tall gets a wide tile (Modern layout)."""
    try:
        width, height = Image.open(io.BytesIO(base64.b64decode(image))).size
    except Exception:  # pylint: disable=broad-except  # an SVG or a broken file: the square tile
        return False
    return width > height * 1.5


def image_box(width, height):
    """(width, height) in mm, each clamped to IMAGE_SIZE_LIMITS; 0 / empty = the default."""
    low, high = IMAGE_SIZE_LIMITS
    w = min(max(float(width or IMAGE_SIZE_DEFAULT[0]), low), high)
    h = min(max(float(height or IMAGE_SIZE_DEFAULT[1]), low), high)
    return round(w, 1), round(h, 1)


class NcDocumentPrintTemplate(models.Model):
    _inherit = 'ncollection.document.type'

    # ---- template & identity
    nc_title = fields.Char(
        string='Document title', translate=True,
        help="Printed as the document's title instead of the standard one (for example \"Tax Invoice\"). The number "
             "of the document follows it. Empty: the standard title.")
    nc_header_text = fields.Text(
        string='Header text', translate=True,
        help="A line printed under the company's details at the top of every page.")
    nc_footer_text = fields.Text(
        string='Footer text', translate=True,
        help="Printed at the bottom of every page, instead of the company's report footer. Empty: the company footer.")
    nc_logo_source = fields.Selection([
        ('company', "Company logo"),
        ('system', "System logo"),
        ('custom', "This document's own logo"),
        ('none', "No logo (company name)"),
    ], string='Logo', default='company', required=True)
    nc_logo = fields.Image(string='Document logo', max_width=600, max_height=300)
    nc_show_company_details = fields.Boolean(
        string='Company details', default=True,
        help="The company's address, tax number, phone and email in the header.")
    # ---- colours & typography
    nc_primary_color = fields.Char(
        string='Accent colour', help="Title, rules and totals. Empty: the company's document colour.")
    nc_text_color = fields.Char(string='Text colour', help="Body text. Empty: dark grey.")
    nc_font = fields.Selection([
        ('default', "Default"), ('sans', "Sans-serif"), ('serif', "Serif"), ('mono', "Monospace"),
    ], string='Font', default='default', required=True)
    nc_font_size = fields.Float(string='Text size (pt)', help="0: the layout's own size (larger in Arabic).")
    # ---- page
    nc_paper_size = fields.Selection([('A4', 'A4'), ('A5', 'A5'), ('Letter', 'Letter'), ('Legal', 'Legal')],
                                     string='Paper size')
    nc_orientation = fields.Selection([('Portrait', 'Portrait'), ('Landscape', 'Landscape')], string='Orientation')
    nc_margin_top = fields.Float(string='Top margin (mm)', default=34)
    nc_margin_bottom = fields.Float(string='Bottom margin (mm)', default=18)
    nc_margin_left = fields.Float(string='Left margin (mm)', default=12)
    nc_margin_right = fields.Float(string='Right margin (mm)', default=12)
    nc_page_numbers = fields.Boolean(string='Page numbers', default=True)
    # ---- sections & columns
    nc_show_customer_address = fields.Boolean(string='Customer address block', default=True)
    nc_show_payment_reference = fields.Boolean(string='Payment reference', default=True)
    nc_show_stamp = fields.Boolean(
        string='Document Stamp', default=True,
        help="On: the Document Stamps that match this kind of document are printed on it (Print, View and Preview are "
             "the same render). Off: this kind prints without a stamp; the stamps and their placement are kept, and "
             "nothing already posted or archived changes.")
    nc_show_quantity = fields.Boolean(string='Quantity column', default=True)
    nc_show_unit_price = fields.Boolean(string='Unit price column', default=True)
    nc_show_discount = fields.Boolean(string='Discount column', default=True)
    nc_show_taxes = fields.Boolean(string='Taxes column', default=True)
    # R03: off by default, so every document already printed keeps printing exactly as before
    nc_show_product_image = fields.Boolean(string='Show Product Images', default=False,
                                           help="A Product Image column on the lines, with each product's own picture "
                                                "(a line without a picture keeps an empty cell).")
    nc_product_image_width = fields.Float(string='Image width (mm)', default=IMAGE_SIZE_DEFAULT[0])
    nc_product_image_height = fields.Float(string='Image height (mm)', default=IMAGE_SIZE_DEFAULT[1])
    # ---- language & direction
    nc_language_mode = fields.Selection([
        ('bilingual', "Bilingual (English and Arabic labels)"),
        ('single', "Document language only"),
    ], string='Labels', default='single', required=True)
    nc_print_lang = fields.Selection(
        selection="_nc_print_lang_selection", string="Print language", default="user", required=True,
        help="The language the document's labels print in. The printing user's language is the standard rule "
             "(N07); a fixed language prints every document of this kind in it. User-entered text (descriptions, "
             "notes) is never translated.")
    nc_direction = fields.Selection([
        ('auto', "Follow the document language"), ('ltr', "Left to right"), ('rtl', "Right to left"),
    ], string='Direction', default='auto', required=True)

    @api.model
    def _nc_print_setting_fields(self):
        return super()._nc_print_setting_fields() | {
            'nc_title', 'nc_header_text', 'nc_footer_text', 'nc_logo_source', 'nc_logo', 'nc_show_company_details',
            'nc_primary_color', 'nc_text_color', 'nc_font', 'nc_font_size', 'nc_page_numbers',
            'nc_show_customer_address', 'nc_show_payment_reference', 'nc_show_stamp', 'nc_language_mode',
            'nc_print_lang',
            'nc_direction', *_PAGE_FIELDS, *COLUMNS}

    @api.constrains('nc_primary_color', 'nc_text_color', 'nc_font_size', *_PAGE_FIELDS)
    def _check_print_template(self):
        for kind in self:
            for color in (kind.nc_primary_color, kind.nc_text_color):
                if color and not _HEX.fullmatch(color):
                    raise ValidationError(self.env._("A colour is a 6-digit hex value such as #0D7FA5."))
            if kind.nc_font_size and not 6 <= kind.nc_font_size <= 16:
                raise ValidationError(self.env._("The text size must be between 6 and 16 pt."))
            for margin in (kind.nc_margin_top, kind.nc_margin_bottom, kind.nc_margin_left, kind.nc_margin_right):
                if not 0 <= (margin or 0) <= 80:
                    raise ValidationError(self.env._("A margin must be between 0 and 80 mm."))

    # ------------------------------------------------------------------ page
    def write(self, vals):
        result = super().write(vals)
        if set(vals) & set(_PAGE_FIELDS) and not self.env.context.get('nc_page_sync'):
            for kind in self:
                kind._nc_sync_page()
        return result

    def _nc_sync_page(self):
        """The page fields become this kind's own paper format (created once, then kept in step). A size and an
        orientation are both needed for a page of its own; clearing them returns to the shared document paper."""
        self.ensure_one()
        Paper = self.env['report.paperformat'].sudo()
        if not (self.nc_paper_size and self.nc_orientation):
            return
        vals = {
            'name': self.env._("Print template: %s", self.name), 'format': self.nc_paper_size,
            'orientation': self.nc_orientation, 'margin_top': self.nc_margin_top,
            'margin_bottom': self.nc_margin_bottom, 'margin_left': self.nc_margin_left,
            'margin_right': self.nc_margin_right, 'header_line': False, 'dpi': 90,
            'header_spacing': max((self.nc_margin_top or 0) - 5, 0),
        }
        paper = self.sudo().paperformat_id
        own = paper and paper.name == vals['name']
        if own:
            paper.write(vals)
        else:
            paper = Paper.create(vals)
        if self.paperformat_id != paper:
            self.with_context(nc_page_sync=True).write({'paperformat_id': paper.id})

    # ------------------------------------------------------------------ what the layout reads
    @api.model
    def _nc_kind_of(self, record):
        """The document type ``record`` prints as (the first by sequence whose report prints its model and whose
        condition holds), or an empty recordset."""
        if not record:
            return self.browse()
        # a document may choose another Print Template of its own kind (account_core: per-invoice Print Settings)
        chosen = record._nc_print_kind_override() if hasattr(record, '_nc_print_kind_override') else None
        if chosen:
            return chosen.sudo()
        kinds = self.sudo().search([('report_ids.model', '=', record._name)])
        return kinds.filtered(lambda kind: kind._nc_matches(record))[:1]

    @api.model
    def _nc_print_options(self, record, company=None):
        """Everything ``external_layout_nc`` needs to print ``record`` the way its Print Template says. Values are
        validated here (colours, fonts, column names), so the template only interpolates trusted strings."""
        kind = self._nc_kind_of(record)
        # Settings > Configure Document Layout renders its live preview with the WIZARD (base.document.layout) as
        # `company`: it mirrors the company's fields (logo, colours, partner) but none of its methods. Print with the
        # real company, and take the colour and logo the user is editing from the wizard so the preview follows them.
        layout = None
        if company is not None and company._name == 'base.document.layout':
            layout, company = company, company.company_id
        company = company or (record.company_id if record and 'company_id' in record._fields else self.env.company)
        logo = False
        source = kind.nc_logo_source if kind else 'company'
        if source == 'company':
            logo = (layout or company)._nc_letterhead_logo()
        elif source == 'custom':
            logo = kind.nc_logo or company._nc_letterhead_logo()
        elif source == 'system':
            brand = self.env['ncollection.product.branding'].sudo()._nc_record()
            logo = brand.logo if brand and 'logo' in brand._fields else company._nc_letterhead_logo()
        hidden = []
        if kind:
            for flag, names in COLUMNS.items():
                if not kind[flag]:
                    hidden += names
        else:                                   # system default: no product image column
            hidden += list(COLUMNS['nc_show_product_image'])
        image_w, image_h = image_box(kind.nc_product_image_width if kind else 0,
                                     kind.nc_product_image_height if kind else 0)
        if kind and kind.nc_primary_color:
            accent = kind.nc_primary_color
        elif layout and _HEX.fullmatch(layout.primary_color or ''):
            accent = layout.primary_color
        else:
            accent = company._nc_document_color()
        partner = company.partner_id
        city = ' '.join(x for x in (partner.zip, partner.city, partner.state_id.name) if x)
        # The company's address WITHOUT a country line: Odoo seeds the main company as United States, and a country
        # alone under the name says nothing a reader needs (the same rule as the financial reports' header).
        company_lines = [x for x in (partner.street, partner.street2, city) if x]
        options = {
            'kind': kind,
            'title': (kind.nc_title or '').strip() if kind else '',
            'header_text': kind.nc_header_text if kind else '',
            'footer_text': kind.nc_footer_text if kind else '',
            'logo': logo,
            'show_company_details': kind.nc_show_company_details if kind else True,
            'accent': accent if _HEX.fullmatch(accent or '') else '#0D7FA5',
            'text': kind.nc_text_color if kind and _HEX.fullmatch(kind.nc_text_color or '') else '',
            'font': FONT_STACKS.get(kind.nc_font if kind else 'default', ''),
            'font_size': kind.nc_font_size if kind and kind.nc_font_size else 0,
            'page_numbers': kind.nc_page_numbers if kind else True,
            'show_address': kind.nc_show_customer_address if kind else True,
            'show_payment_reference': kind.nc_show_payment_reference if kind else True,
            'single_language': bool(kind and kind.nc_language_mode == 'single'),
            'direction': kind.nc_direction if kind else 'auto',
            'print_lang': kind.nc_print_lang if kind else 'user',
            'language_mode': kind.nc_language_mode if kind else 'single',
            'hidden_cells': hidden,
            'image_w': image_w,
            'image_h': image_h,
            'company_lines': company_lines,
        }
        # one document's own Print Settings, on top of its template (never stored on the template or the company)
        if record and hasattr(record, '_nc_print_options_overlay'):
            options = record._nc_print_options_overlay(options)
        details = [line.strip() for line in html2plaintext((layout or company).company_details or '').split('\n')]
        options['modern'] = {
            'deep': deep_color(options['accent']), 'wide_logo': bool(logo) and is_wide(logo),
            'trn': company.vat or ('nc_trn' in partner._fields and partner.nc_trn) or '',
            # the name is printed above them already
            'details': [line for line in details if line and line != company.name],
        }
        return options

    # ------------------------------------------------------------------ preview
    def action_nc_preview(self):
        """Open the most recent document of this kind exactly as Print produces it (the same report, the same
        settings, the same renderer). A setting saved here shows in the next preview and in every print."""
        self.ensure_one()
        report = self.report_ids[:1]
        if not report:
            raise UserError(self.env._("%s has no report to preview.", self.name))
        Model = self.env[report.model]
        domain = ast.literal_eval(self.record_domain or '[]')
        sample = Model.search(domain, limit=1, order='id desc')
        if not sample:
            raise UserError(self.env._(
                "There is no %s yet to preview. Create one, and its preview shows these settings.", self.name))
        if hasattr(sample, '_nc_print_report'):
            # the report its View and Print use (nc.document.print.mixin), so Preview cannot pick another one
            report = sample._nc_print_report() or report
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': '/report/pdf/%s/%s' % (report.report_name, sample.id)}


class DocumentTypePrintLanguage(models.Model):
    """Requirement 06: the language a printed document's labels are rendered in, and the bilingual second language.

    Before this, a document's labels followed ONLY its partner's language (Odoo's ``report_invoice``: ``t-lang`` =
    ``o.partner_id.lang``), and "Bilingual" was a CSS rule for Arabic label spans no template carried: a workspace
    printing for an English-speaking customer always got an English PDF, whatever its Print Settings said.
    """
    _inherit = 'ncollection.document.type'

    @api.model
    def _nc_print_lang_selection(self):
        return [('user', self.env._("Printing user's language")),
                ('partner', self.env._("Customer's language")), ('company', self.env._("Company language"))] + [
            (code, name) for code, name in self.env['res.lang'].get_installed()]

    @api.model
    def _nc_resolve_print_langs(self, record, options, company=None):
        """``(language, second language or False)`` for ``record`` from the resolved print ``options``.

        Precedence is the one ``options`` already carries (document > Print Template > company > system). A language
        that is not installed falls back to the next rule, never to an error. The second language is the other one of
        English / Arabic, only when bilingual is chosen and that language is installed."""
        installed = [code for code, _name in self.env['res.lang'].get_installed()]
        company = company or (record.company_id if record and 'company_id' in record._fields else self.env.company)
        choice = options.get('print_lang') or 'user'
        partner = record.partner_id if record and 'partner_id' in record._fields else False
        candidates = []
        if choice not in ('partner', 'company', 'user'):
            candidates.append(choice)
        if choice == 'user':
            # N07: the ERP language of the person printing (never the render context, which the report itself sets)
            candidates.append(self.env.user.lang)
        if choice == 'partner' and partner:
            candidates.append(partner.lang)
        candidates += [company.partner_id.lang, self.env.lang, 'en_US']
        lang = next((code for code in candidates if code in installed), installed[0] if installed else 'en_US')
        second = False
        if options.get('language_mode') == 'bilingual':
            if lang.split('_')[0] == 'ar':
                second = 'en_US' if 'en_US' in installed else False
            else:
                second = next((code for code in ['ar_001'] + installed if code in installed and code.startswith('ar')),
                              False)
        return lang, second
