# -*- coding: utf-8 -*-
"""Per-document Print Settings, shared by invoices / bills (ncollection_account_core), quotations / sales orders
(ncollection_sale_documents) and RFQs / purchase orders (ncollection_purchase_documents) - REQ-006 C4 / C5.

Two abstract models, one behaviour:

* ``nc.print.setting.mixin``  - ONE row of settings that belongs to ONE document (``_nc_document_field``). Empty or
  "Default" follows the document's Print Template and the company's document layout. Values are validated here and
  overlaid on the ONE resolver of print options (``ncollection.document.type._nc_print_options``); nothing is ever
  written to the company, the template or another document.
* ``nc.print.setting.host.mixin`` - the ORDER side: finds its row, answers the print pipeline's hooks (kind override,
  options overlay, languages, paper) and opens the dialog.

Who may change it: whoever may write the document (checked on every create / write / unlink). The Document Stamp
switch keeps its own stricter rule (``nc.document.stamp.mixin``).
"""
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.addons.ncollection_branding.models.document_print_template import COLUMNS, FONT_STACKS, image_box

_HEX = re.compile(r'^#[0-9A-Fa-f]{6}$')
TRI = [('default', 'Default'), ('show', 'Show'), ('hide', 'Hide')]
# switch of the document -> flag of the Print Template (its cells: COLUMNS, the one list of printed cell names)
COLUMN_FLAGS = {
    'show_quantity': 'nc_show_quantity',
    'show_unit_price': 'nc_show_unit_price',
    'show_discount': 'nc_show_discount',
    'show_taxes': 'nc_show_taxes',
    'show_product_image': 'nc_show_product_image',
}


class NcPrintSettingMixin(models.AbstractModel):
    _name = 'nc.print.setting.mixin'
    _description = 'Print Settings of one document'

    _nc_document_field = None           # the Many2one to the document (concrete models)

    title = fields.Char(help="Empty: the template's title.")
    header_text = fields.Text(string='Tagline / header text')
    footer_text = fields.Text(string='Footer text')
    show_company_details = fields.Selection(TRI, string='Company address', default='default', required=True)
    primary_color = fields.Char(string='Accent colour')
    text_color = fields.Char(string='Text colour')
    font = fields.Selection([('default', 'Template font'), ('sans', 'Sans-serif'), ('serif', 'Serif'),
                             ('mono', 'Monospace')], default='default', required=True)
    font_size = fields.Float(string='Text size (pt)', help="0: the template's size.")
    paper_size = fields.Selection([('A4', 'A4'), ('A5', 'A5'), ('Letter', 'Letter'), ('Legal', 'Legal')])
    orientation = fields.Selection([('Portrait', 'Portrait'), ('Landscape', 'Landscape')])
    # ---- sections & columns
    show_customer_address = fields.Selection(TRI, string='Customer address', default='default', required=True)
    show_quantity = fields.Selection(TRI, string='Quantity column', default='default', required=True)
    show_unit_price = fields.Selection(TRI, string='Unit price column', default='default', required=True)
    show_discount = fields.Selection(TRI, string='Discount column', default='default', required=True)
    show_taxes = fields.Selection(TRI, string='Taxes column', default='default', required=True)
    show_product_image = fields.Selection(TRI, string='Show Product Images', default='default', required=True)
    product_image_width = fields.Float(string='Image width (mm)', help="0: the template's size.")
    product_image_height = fields.Float(string='Image height (mm)', help="0: the template's size.")
    show_payment_terms = fields.Selection(TRI, string='Payment terms', default='default', required=True)
    show_notes = fields.Selection(TRI, string='Notes', default='default', required=True,
                                  help="The document's Terms and Conditions / notes.")
    # ---- language: Default = the Print Template's choice
    print_lang = fields.Selection(selection='_nc_print_lang_selection', string='Print language', default='default',
                                  required=True)
    language_mode = fields.Selection([('default', 'Default'), ('single', 'Document language only'),
                                      ('bilingual', 'Bilingual (English and Arabic)')],
                                     string='Labels', default='default', required=True)
    direction = fields.Selection([('default', 'Default'), ('auto', 'Follow the language'), ('ltr', 'Left to right'),
                                  ('rtl', 'Right to left')], default='default', required=True)

    @api.model
    def _nc_print_lang_selection(self):
        return [('default', self.env._("Default"))] + self.env['ncollection.document.type']._nc_print_lang_selection()

    def _nc_document(self):
        return self[self._nc_document_field]

    @api.constrains('primary_color', 'text_color', 'font_size', 'paper_size', 'orientation')
    def _check_values(self):
        for rec in self:
            for color in (rec.primary_color, rec.text_color):
                if color and not _HEX.fullmatch(color):
                    raise ValidationError(self.env._("A colour is a 6-digit hex value such as #1F5F8F."))
            if rec.font_size and not 6 <= rec.font_size <= 16:
                raise ValidationError(self.env._("The text size must be between 6 and 16 pt."))
            if bool(rec.paper_size) != bool(rec.orientation):
                raise ValidationError(self.env._("Choose both the paper size and the orientation, or neither."))

    # ------------------------------------------------------------------ access: the document's own write right
    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._nc_document().check_access('write')
        return records

    def write(self, vals):
        name = self._nc_document_field
        if name in vals and any(rec[name].id != vals[name] for rec in self):
            raise ValidationError(self.env._("Print Settings belong to their document."))
        self._nc_document().check_access('write')
        return super().write(vals)

    def unlink(self):
        self._nc_document().check_access('write')
        return super().unlink()

    # ------------------------------------------------------------------ what the print pipeline reads
    def _nc_apply(self, options):
        """Overlay these settings on the template's ``options`` (a copy is returned; values validated)."""
        self.ensure_one()
        opts = dict(options)
        if self.title:
            opts['title'] = self.title.strip()
        if self.header_text:
            opts['header_text'] = self.header_text
        if self.footer_text:
            opts['footer_text'] = self.footer_text
        if self.show_company_details != 'default':
            opts['show_company_details'] = self.show_company_details == 'show'
        if self.primary_color and _HEX.fullmatch(self.primary_color):
            opts['accent'] = self.primary_color
        if self.text_color and _HEX.fullmatch(self.text_color):
            opts['text'] = self.text_color
        if self.font != 'default':
            opts['font'] = FONT_STACKS.get(self.font, '')
        if self.font_size:
            opts['font_size'] = self.font_size
        if self.show_customer_address != 'default':
            opts['show_address'] = self.show_customer_address == 'show'
        hidden = list(opts.get('hidden_cells') or [])
        for name, flag in COLUMN_FLAGS.items():
            cells = COLUMNS[flag]
            if self[name] == 'hide':
                hidden += [cell for cell in cells if cell not in hidden]
            elif self[name] == 'show':
                hidden = [cell for cell in hidden if cell not in cells]
        opts['hidden_cells'] = hidden
        if self.product_image_width or self.product_image_height:
            opts['image_w'], opts['image_h'] = image_box(self.product_image_width or opts.get('image_w'),
                                                         self.product_image_height or opts.get('image_h'))
        if self.print_lang != 'default':
            opts['print_lang'] = self.print_lang
        if self.language_mode != 'default':
            opts['language_mode'] = self.language_mode
            opts['single_language'] = self.language_mode == 'single'
        if self.direction != 'default':
            opts['direction'] = self.direction
        return opts

    def _nc_paperformat(self):
        """A page of its own for this document (created once per size / orientation, shared by every document that
        asks for the same page), or False for the template's page."""
        self.ensure_one()
        if not (self.paper_size and self.orientation):
            return False
        Paper = self.env['report.paperformat'].sudo()
        name = 'NCollection document %s %s' % (self.paper_size, self.orientation)
        paper = Paper.search([('name', '=', name)], limit=1)
        if not paper:
            base = self.env.ref('ncollection_branding.paperformat_nc_document', raise_if_not_found=False)
            vals = {'name': name, 'format': self.paper_size, 'orientation': self.orientation, 'dpi': 90,
                    'header_line': False}
            if base:
                vals.update({f: base[f] for f in ('margin_top', 'margin_bottom', 'margin_left', 'margin_right',
                                                  'header_spacing')})
            paper = Paper.create(vals)
        return paper

    # ------------------------------------------------------------------ dialog actions
    def action_save(self):
        return {'type': 'ir.actions.act_window_close'}

    def action_preview(self):
        """The very PDF Print produces, with these settings."""
        self.ensure_one()
        return self._nc_document().action_nc_view()

    def action_reset(self):
        """Reset to Company Defaults: this document follows its Print Template and the company layout again."""
        document = self._nc_document()
        self.unlink()
        if document.nc_stamp_mode != 'default' and document.nc_stamp_mode_editable:
            document.nc_stamp_mode = 'default'
        return {'type': 'ir.actions.act_window_close'}


class NcPrintSettingHostMixin(models.AbstractModel):
    """A quotation / order / RFQ that has its own Print Settings (the same hooks an invoice answers)."""
    _name = 'nc.print.setting.host.mixin'
    _description = 'Document with its own Print Settings'

    _nc_print_setting_model = None
    _nc_print_setting_view = None

    def _nc_print_setting(self):
        self.ensure_one()
        Setting = self.env[self._nc_print_setting_model].sudo()
        if not self.id or not isinstance(self.id, int):
            return Setting.browse()
        return Setting.search([(Setting._nc_document_field, '=', self.id)], limit=1)

    def _nc_print_context(self):
        context = super()._nc_print_context()
        setting = self._nc_print_setting()
        paper = setting._nc_paperformat() if setting else False
        return dict(context, nc_print_paperformat_id=paper.id) if paper else context

    def _nc_print_kind_override(self):
        return self._nc_print_setting().template_id or None

    def _nc_print_options_overlay(self, options):
        setting = self._nc_print_setting()
        return setting._nc_apply(options) if setting else options

    def _nc_print_options(self):
        self.ensure_one()
        return self.env['ncollection.document.type']._nc_print_options(self, self.company_id.sudo())

    def _nc_generic_print_options(self):
        """The effective options when the company prints with one of Odoo's own layouts; False under the NCollection
        layout, which applies them itself (never twice)."""
        self.ensure_one()
        if 'external_layout_nc' in (self.company_id.sudo().external_report_layout_id.key or ''):
            return False
        options = self._nc_print_options()
        setting, kind = self._nc_print_setting(), options.get('kind')
        options['accent_set'] = bool((setting and setting.primary_color) or (kind and kind.nc_primary_color))
        return options

    def _nc_print_langs(self):
        """An order is addressed to its partner and has always printed in the PARTNER's language: that stays the
        default. "Printing user's language" is a Print Template's untouched default (the invoices' rule, N07), so on
        an order it counts only when chosen on the document itself; any other template language is a real choice."""
        options, setting = self._nc_print_options(), self._nc_print_setting()
        if options.get('print_lang') in (None, 'user') and not (setting and setting.print_lang == 'user'):
            options = dict(options, print_lang='partner')
        return self.env['ncollection.document.type']._nc_resolve_print_langs(self, options, self.company_id.sudo())

    def _nc_print_direction(self):
        options = self._nc_print_options()
        if options.get('direction') in ('rtl', 'ltr'):
            return options['direction']
        return self.env['res.lang']._get_data(code=self._nc_print_langs()[0]).direction or 'ltr'

    def _nc_print_sections(self):
        """Payment terms / notes: this document's own switches ('Default' and 'Show' print what the report prints)."""
        setting = self._nc_print_setting()
        return {name: not (setting and setting[name] == 'hide') for name in ('show_payment_terms', 'show_notes')}

    def _nc_print_product_image(self):
        options = self._nc_print_options()
        return {'show': 'td_nc_product_image' not in (options.get('hidden_cells') or []),
                'w': options.get('image_w') or 30.0, 'h': options.get('image_h') or 20.0}

    def _nc_print_span(self, span, display_discount=True, display_taxes=True):
        """The colspan of a section / combo row once the hidden columns are gone and the image column is there: a
        fixed span would push the section's total out of the Amount column."""
        hidden = self._nc_print_options().get('hidden_cells') or []
        shown = {'nc_show_quantity': True, 'nc_show_unit_price': True, 'nc_show_discount': display_discount,
                 'nc_show_taxes': display_taxes}
        gone = sum(1 for flag, there in shown.items() if there and COLUMNS[flag][0] in hidden)
        return max(1, span - gone + (1 if self._nc_print_product_image()['show'] else 0))

    def action_nc_print_settings(self):
        """Print Settings of THIS document: a dialog over its own row (created on first save)."""
        self.ensure_one()
        self.check_access('write')
        setting = self._nc_print_setting()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Print Settings — %s", self.display_name),
            'res_model': setting._name, 'view_mode': 'form', 'target': 'new', 'res_id': setting.id or False,
            'views': [(self.env.ref(self._nc_print_setting_view).id, 'form')],
            'context': {'default_%s' % setting._nc_document_field: self.id},
        }
