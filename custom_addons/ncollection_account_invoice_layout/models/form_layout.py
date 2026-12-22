# -*- coding: utf-8 -*-
"""Requirements 08 / 09 / 10: Form Layout & Field Management for invoices, bills, credit notes, payments and (REQ-006)
quotations / sales orders and RFQs / purchase orders.

ONE configuration per (company, document type): the fields, tabs and invoice-line columns of that document's form
(label, shown / hidden, order), default values of NEW documents, the number of empty invoice lines offered, and the
size of the product image on invoice lines. No code, no XML from the user: only names that exist on the form and
plain values, validated here.

HOW IT REACHES THE FORM. Odoo builds each form from its views; ``account.move`` / ``account.payment`` ``_get_view``
adapt that arch for the document type the form is opened for (``default_move_type`` / payment type in the context)
and the user's CURRENT company, and the view cache is keyed by both - one company's layout never reaches another.

WHAT CAN NEVER BE CHANGED. Hiding is presentation only: every server constraint, required field, tax and posting
rule stays in force. Fields the accounting needs to be visible (PROTECTED: partner, dates, journal, currency, lines,
totals, taxes, state, company...) cannot be hidden; the screen says so. A default never overrides a value the user
typed, a partner's own payment terms (Odoo's partner onchange runs after defaults), product prices, fiscal positions
or taxes; it applies to NEW documents only.
"""
import json

from lxml import etree

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.safe_eval import safe_eval

FORM_TYPES = [
    ('out_invoice', 'Customer Invoice'), ('in_invoice', 'Vendor Bill'),
    ('out_refund', 'Customer Credit Note'), ('in_refund', 'Vendor Credit Note'),
    ('customer_inbound', 'Customer Payment / Receipt'), ('supplier_outbound', 'Supplier Payment'),
    ('supplier_inbound', 'Supplier Receipt / Refund'), ('customer_outbound', 'Customer Refund Payment'),
    ('sale_order', 'Quotation / Sales Order'), ('purchase_order', 'Request for Quotation / Purchase Order'),
]
MOVE_FORM_TYPES = ('out_invoice', 'in_invoice', 'out_refund', 'in_refund')
# REQ-006 B3: ONE layout per order model. A quotation becomes the sales order (an RFQ the purchase order) on the same
# record and the same form, so two layouts would make fields move or vanish at the moment of confirmation.
ORDER_FORM_TYPES = {'sale_order': 'sale.order', 'purchase_order': 'purchase.order'}
# document model -> (its lines field, the line model): the documents whose line columns can be arranged
LINES_OF = {'account.move': ('invoice_line_ids', 'account.move.line'),
            'sale.order': ('order_line', 'sale.order.line'),
            'purchase.order': ('order_line', 'purchase.order.line')}
# never hidden: the accounting reads them, the law requires them, or they decide what is posted
PROTECTED = {
    'account.move': {'partner_id', 'invoice_date', 'date', 'invoice_date_due', 'journal_id', 'currency_id',
                     'invoice_line_ids', 'line_ids', 'amount_total', 'amount_untaxed', 'amount_tax', 'tax_totals',
                     'state', 'company_id', 'move_type', 'name', 'fiscal_position_id'},
    'account.payment': {'partner_id', 'amount', 'currency_id', 'journal_id', 'date', 'payment_type', 'partner_type',
                        'state', 'company_id', 'destination_account_id', 'nc_counterpart_type',
                        'nc_counterpart_account_id'},
    'account.move.line': {'product_id', 'name', 'quantity', 'price_unit', 'tax_ids', 'price_subtotal',
                          'price_total', 'account_id', 'display_type', 'sequence'},
    'sale.order': {'partner_id', 'partner_invoice_id', 'partner_shipping_id', 'date_order', 'currency_id',
                   'pricelist_id', 'order_line', 'amount_total', 'amount_untaxed', 'amount_tax', 'tax_totals', 'state',
                   'company_id', 'name', 'fiscal_position_id', 'warehouse_id'},
    'sale.order.line': {'product_id', 'product_template_id', 'name', 'product_uom_qty', 'product_uom_id', 'price_unit',
                        'tax_ids', 'price_subtotal', 'price_total', 'nc_amount', 'nc_total_incl', 'display_type',
                        'sequence', 'qty_delivered', 'qty_invoiced'},
    'purchase.order': {'partner_id', 'date_order', 'date_planned', 'currency_id', 'order_line', 'amount_total',
                       'amount_untaxed', 'amount_tax', 'tax_totals', 'state', 'company_id', 'name',
                       'fiscal_position_id', 'picking_type_id'},
    'purchase.order.line': {'product_id', 'name', 'product_qty', 'product_uom_id', 'price_unit', 'tax_ids',
                            'price_subtotal', 'price_total', 'nc_amount', 'nc_total_incl', 'display_type', 'sequence',
                            'qty_received', 'qty_invoiced', 'date_planned'},
}
# defaults offered (safe: they never decide a tax, an account or a posting)
DEFAULTABLE = {
    'account.move': {'partner_id', 'invoice_payment_term_id', 'ref', 'narration', 'invoice_user_id',
                     'invoice_origin', 'partner_bank_id'},
    'account.payment': {'partner_id', 'amount', 'memo'},
    'account.move.line': {'quantity', 'discount', 'name', 'price_unit'},
    'sale.order': {'partner_id', 'client_order_ref', 'payment_term_id', 'note', 'user_id', 'origin'},
    'sale.order.line': {'product_uom_qty'},
    'purchase.order': {'partner_id', 'partner_ref', 'payment_term_id', 'note', 'user_id', 'origin'},
    'purchase.order.line': {'product_qty'},
}
MM_TO_PX = 96 / 25.4


def form_type_of(model, context):
    if model == 'account.move':
        move_type = context.get('default_move_type')
        return move_type if move_type in MOVE_FORM_TYPES else False
    if model == 'account.payment':
        partner_type = context.get('default_partner_type')
        payment_type = context.get('default_payment_type')
        if partner_type in ('customer', 'supplier') and payment_type in ('inbound', 'outbound'):
            return '%s_%s' % (partner_type, payment_type)
    return next((code for code, name in ORDER_FORM_TYPES.items() if name == model), False)


class FormLayout(models.Model):
    _name = 'ncollection.form.layout'
    _description = 'Form Layout & Field Management'
    _inherit = ['mail.thread']
    _order = 'company_id, form_type'
    _rec_name = 'form_type'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, index=True,
                                 ondelete='cascade')
    form_type = fields.Selection(FORM_TYPES, string='Document', required=True, tracking=True)
    item_ids = fields.One2many('ncollection.form.layout.item', 'layout_id', string='Fields, Tabs and Columns',
                               copy=True)
    empty_lines = fields.Integer(string='Default Empty Lines', default=0, tracking=True,
                                 help="Real, editable lines a NEW document opens with. A line nobody typed into is "
                                      "discarded when the document is saved: never stored, posted, totalled or "
                                      "printed.")
    image_width_mm = fields.Float(string='Product Image Width (mm)', default=30.0, tracking=True)
    image_height_mm = fields.Float(string='Product Image Height (mm)', default=20.0, tracking=True)
    is_move = fields.Boolean(compute='_compute_is_move', help="The document has lines whose columns can be arranged.")

    _unique_layout = models.Constraint('unique(company_id, form_type)',
                                       'This document already has a layout in this company.')

    @api.depends('form_type')
    def _compute_is_move(self):
        for layout in self:
            layout.is_move = layout.form_type in MOVE_FORM_TYPES or layout.form_type in ORDER_FORM_TYPES

    @api.constrains('empty_lines', 'image_width_mm', 'image_height_mm')
    def _check_numbers(self):
        for layout in self:
            if not 0 <= layout.empty_lines <= 30:
                raise ValidationError(self.env._("Default empty lines: between 0 and 30."))
            for value in (layout.image_width_mm, layout.image_height_mm):
                if not 5 <= value <= 120:
                    raise ValidationError(self.env._("The image size is between 5 and 120 mm."))

    # ------------------------------------------------------------------ reading
    @api.model
    def _nc_for(self, form_type, company=None):
        if not form_type:
            return self.browse()
        company = company or self.env.company
        return self.sudo().search([('company_id', '=', company.id), ('form_type', '=', form_type)], limit=1)

    @api.model
    def nc_line_settings(self, form_type=False):
        """For the invoice-lines list (image box, empty lines). Any internal user of the company may read it."""
        layout = self._nc_for(form_type or 'out_invoice')
        width = layout.image_width_mm if layout else 30.0
        height = layout.image_height_mm if layout else 20.0
        return {'empty_lines': layout.empty_lines if layout else 0,
                'image_width_px': round(width * MM_TO_PX), 'image_height_px': round(height * MM_TO_PX),
                'image_width_mm': width, 'image_height_mm': height}

    # ------------------------------------------------------------------ hooks of the order models
    # (nc.order.form.mixin, ncollection_core: it finds this model in the registry, so Sales / Purchase never depend
    # on the Accounting companion)
    @api.model
    def _nc_view_cache_key(self, records, key, view_type, options):
        return _cache_key(records, key, view_type, options)

    @api.model
    def _nc_apply_to_view(self, records, arch, options):
        layout = _layout_of(_view_records(records, options))
        return apply_layout(self.env, records._name, arch, layout) if layout else arch

    @api.model
    def _nc_document_defaults(self, records, values, fields_list):
        return _defaults(records, values, fields_list)

    # ------------------------------------------------------------------ the fields a form offers
    def _nc_model(self):
        self.ensure_one()
        if self.form_type in ORDER_FORM_TYPES:
            return ORDER_FORM_TYPES[self.form_type]
        return 'account.move' if self.form_type in MOVE_FORM_TYPES else 'account.payment'

    @api.model
    def _nc_available(self, form_type):
        """Whether the application of this document is installed (an order kind without Sales / Purchase is not
        offered, and a layout kept from before the application was removed is simply unused)."""
        model = ORDER_FORM_TYPES.get(form_type)
        return not model or model in self.env

    def _nc_type_context(self):
        """The context that opens a NEW document of this kind."""
        self.ensure_one()
        model = self._nc_model()
        if model == 'account.move':
            return {'default_move_type': self.form_type}
        if model == 'account.payment':
            partner_type, payment_type = self.form_type.split('_')
            return {'default_partner_type': partner_type, 'default_payment_type': payment_type}
        return {}

    def _nc_form_arch(self):
        model = self._nc_model()
        if model not in self.env:
            raise ValidationError(self.env._("The application of this document is not installed."))
        arch = self.env[model].with_context(**self._nc_type_context(), nc_layout_raw=True).get_views(
            [(False, 'form')])['views']['form']['arch']
        return etree.fromstring(arch)

    def action_load_items(self):
        """Fill the list with every field, tab and line column the form shows (existing lines are kept)."""
        for layout in self:
            model = layout._nc_model()
            Model = self.env[model]
            arch = layout._nc_form_arch()
            have = {(item.kind, item.name) for item in layout.item_ids}
            new, seq = [], 10
            for page in arch.iter('page'):
                name = page.get('name')
                if name and ('tab', name) not in have:
                    new.append({'kind': 'tab', 'name': name, 'original_label': page.get('string') or name,
                                'sequence': seq})
                    seq += 10
            for node in arch.iter('field'):
                name = node.get('name')
                if (not name or name not in Model._fields or node.get('invisible') in ('1', 'True', 'true')
                        or any(a.tag in ('list', 'kanban', 'form') for a in node.iterancestors()
                               if a is not arch)):
                    continue
                if ('field', name) not in have:
                    have.add(('field', name))
                    new.append({'kind': 'field', 'name': name, 'sequence': seq,
                                'original_label': node.get('string') or Model._fields[name].string})
                    seq += 10
            if model in LINES_OF:
                lines_field, line_model = LINES_OF[model]
                lines = arch.xpath("//field[@name='%s']/list/field" % lines_field)
                Line = self.env[line_model]
                for node in lines:
                    name = node.get('name')
                    if name in Line._fields and ('line_column', name) not in have and node.get(
                            'column_invisible') not in ('1', 'True', 'true'):
                        have.add(('line_column', name))
                        new.append({'kind': 'line_column', 'name': name, 'sequence': seq,
                                    'original_label': node.get('string') or Line._fields[name].string})
                        seq += 10
            layout.write({'item_ids': [(0, 0, vals) for vals in new]})
        return True

    def action_reset(self):
        """Reset to defaults: this document type shows Odoo's own form again."""
        self.item_ids.unlink()
        self.write({'empty_lines': 0, 'image_width_mm': 30.0, 'image_height_mm': 20.0})
        return True

    def action_preview(self):
        """A NEW document of this type, in a dialog, with the layout as saved: nothing is created unless saved."""
        self.ensure_one()
        model = self._nc_model()
        return {'type': 'ir.actions.act_window', 'res_model': model, 'view_mode': 'form', 'target': 'new',
                'name': self.env._("Preview: %s", dict(self._fields['form_type']._description_selection(self.env))[
                    self.form_type]), 'context': self._nc_type_context()}

    def write(self, vals):
        result = super().write(vals)
        self.env.registry.clear_cache('templates')
        return result

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env.registry.clear_cache('templates')
        return records


class FormLayoutItem(models.Model):
    _name = 'ncollection.form.layout.item'
    _description = 'Form Layout field, tab or column'
    _order = 'layout_id, kind, sequence, id'

    layout_id = fields.Many2one('ncollection.form.layout', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='layout_id.company_id', store=True)
    kind = fields.Selection([('field', 'Field'), ('tab', 'Tab'), ('line_column', 'Invoice line column')],
                            required=True)
    name = fields.Char(string='Technical Name', required=True)
    original_label = fields.Char()
    label = fields.Char(help="Empty: the original label.")
    hidden = fields.Boolean()
    sequence = fields.Integer(default=10)
    default_value = fields.Char(string='Default for New Documents',
                                help="Text or number; for a link (customer, payment terms...) the record's ID. Empty: "
                                     "Odoo's own default.")
    protected = fields.Boolean(compute='_compute_protected')
    defaultable = fields.Boolean(compute='_compute_protected')
    restriction = fields.Char(compute='_compute_protected')

    def _nc_target_model(self):
        self.ensure_one()
        if not self.layout_id.form_type:
            return False
        model = self.layout_id._nc_model()
        if model not in self.env:
            return False
        return LINES_OF[model][1] if self.kind == 'line_column' and model in LINES_OF else model

    @api.depends('kind', 'name', 'layout_id.form_type')
    def _compute_protected(self):
        for item in self:
            model = item._nc_target_model()
            item.protected = item.kind != 'tab' and item.name in PROTECTED.get(model, set())
            item.defaultable = item.kind != 'tab' and item.name in DEFAULTABLE.get(model, set())
            if item.protected:
                item.restriction = self.env._("Required for the accounting: it can be renamed or moved, never hidden.")
            elif item.kind != 'tab' and not item.defaultable:
                item.restriction = self.env._("No default: it would decide a tax, an account or a posting.")
            else:
                item.restriction = False

    @api.constrains('hidden', 'default_value', 'name', 'kind')
    def _check_item(self):
        for item in self:
            model = item._nc_target_model()
            if item.kind != 'tab' and model and item.name not in self.env[model]._fields:
                raise ValidationError(self.env._("%s is not a field of this document.", item.name))
            if item.hidden and item.protected:
                raise ValidationError(self.env._("%(field)s is required for the accounting and cannot be hidden.",
                                                 field=item.original_label or item.name))
            if item.default_value:
                if not item.defaultable:
                    raise ValidationError(self.env._("%(field)s cannot have a default.",
                                                     field=item.original_label or item.name))
                item._nc_default_python()        # validates

    def _nc_default_python(self):
        """The default as a value Odoo accepts, or raise."""
        self.ensure_one()
        model = self._nc_target_model()
        field = self.env[model]._fields[self.name]
        raw = (self.default_value or '').strip()
        invalid = ValidationError(self.env._("%(value)s is not a valid default for %(field)s.", value=raw,
                                             field=self.original_label or self.name))
        try:
            if field.type == 'many2one':
                record = self.env[field.comodel_name].browse(int(raw)).exists()
                if not record:
                    raise ValueError
                company = record.company_id if 'company_id' in record._fields else False
                if company and company != self.layout_id.company_id:
                    raise ValueError
                return record.id
            if field.type in ('float', 'monetary'):
                number = float(raw)
                if number != number or number in (float('inf'), float('-inf')):
                    raise ValueError
                return number
            if field.type == 'integer':
                return int(raw)
            if field.type in ('char', 'text', 'html'):
                return raw
        except (ValueError, TypeError):
            raise invalid from None
        raise invalid

    def write(self, vals):
        result = super().write(vals)
        self.env.registry.clear_cache('templates')
        return result

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env.registry.clear_cache('templates')
        return records

    def unlink(self):
        result = super().unlink()
        self.env.registry.clear_cache('templates')
        return result


# ---------------------------------------------------------------------- applying a layout to Odoo's form
def apply_layout(env, model, arch, layout):
    """Adapt the form ``arch`` (lxml) to ``layout``: labels, hidden (never a protected field), order, tabs, invoice
    line columns. Nodes the layout does not name keep their place."""
    if not layout:
        return arch
    items = layout.item_ids
    fields_ = {i.name: i for i in items if i.kind == 'field'}
    tabs = {i.name: i for i in items if i.kind == 'tab'}
    cols = {i.name: i for i in items if i.kind == 'line_column'}

    def top_level(node):
        return not any(a.tag in ('list', 'kanban') for a in node.iterancestors())

    # fields
    for node in [n for n in arch.iter('field') if n.get('name') in fields_ and top_level(n)]:
        item = fields_[node.get('name')]
        if item.label:
            node.set('string', item.label)
            for label in arch.xpath("//label[@for='%s']" % item.name):
                label.set('string', item.label)
        if item.hidden and not item.protected:
            node.set('invisible', '1')
            for label in arch.xpath("//label[@for='%s']" % item.name):
                label.set('invisible', '1')
    # order of fields inside each group: configured fields take the configured order in the slots they occupy
    for parent in {n.getparent() for n in arch.iter('field') if n.get('name') in fields_ and top_level(n)}:
        if parent is None:
            continue
        slots = [c for c in parent if c.tag == 'field' and c.get('name') in fields_]
        ordered = sorted(slots, key=lambda c: (fields_[c.get('name')].sequence, slots.index(c)))
        if ordered != slots:
            positions = [list(parent).index(c) for c in slots]
            for c in slots:
                parent.remove(c)
            for pos, c in sorted(zip(positions, ordered), key=lambda pc: pc[0]):
                parent.insert(pos, c)
    # tabs: label, hidden, order
    for notebook in arch.iter('notebook'):
        pages = [p for p in notebook if p.tag == 'page']
        for page in pages:
            item = tabs.get(page.get('name'))
            if item:
                if item.label:
                    page.set('string', item.label)
                if item.hidden:
                    page.set('invisible', '1')
        named = [p for p in pages if p.get('name') in tabs]
        if named:
            ordered = sorted(named, key=lambda p: (tabs[p.get('name')].sequence, named.index(p)))
            positions = [list(notebook).index(p) for p in named]
            for p in named:
                notebook.remove(p)
            for pos, p in sorted(zip(positions, ordered), key=lambda pp: pp[0]):
                notebook.insert(pos, p)
    # invoice-line columns + line defaults (context of the one2many)
    if model in LINES_OF:
        for lines in arch.xpath("//field[@name='%s']" % LINES_OF[model][0]):
            for node in lines.xpath("./list/field"):
                item = cols.get(node.get('name'))
                if not item:
                    continue
                if item.label:
                    node.set('string', item.label)
                if item.hidden and not item.protected:
                    node.set('column_invisible', '1')
            # Requirement 08: the configured column order (a user's own Arrange columns still applies on top)
            for line_list in lines.xpath('./list'):
                named = [c for c in line_list if c.tag == 'field' and c.get('name') in cols]
                ordered = sorted(named, key=lambda c: (cols[c.get('name')].sequence, named.index(c)))
                if ordered != named:
                    positions = [list(line_list).index(c) for c in named]
                    for c in named:
                        line_list.remove(c)
                    for pos, c in sorted(zip(positions, ordered), key=lambda pc: pc[0]):
                        line_list.insert(pos, c)
            line_defaults = {'default_%s' % i.name: i._nc_default_python() for i in cols.values() if i.default_value}
            if line_defaults:
                context = lines.get('context') or '{}'
                extra = ', '.join('%r: %s' % (k, json.dumps(v)) for k, v in line_defaults.items())
                head = context.rstrip()[:-1].rstrip().rstrip(',')
                lines.set('context', head + (', ' if context.strip() != '{}' else '')
                          + extra + '}')
    return arch


def _layout_of(records):
    if records.env.context.get('nc_layout_raw'):
        return records.env['ncollection.form.layout']
    return records.env['ncollection.form.layout']._nc_for(form_type_of(records._name, records.env.context))


def _view_records(records, options):
    """The records to look the layout up with, for a form requested by the WEB CLIENT.

    Odoo 19's web client strips every ``default_*`` key from the context it sends to ``get_views`` (view_service.js
    filteredContext), so ``default_move_type`` never reached this lookup from the browser: the layout was applied in
    tests and server calls but NOT on the real invoice screen. The request carries the ``action_id``; the document type
    is read from that action's own context (same model only, evaluated safely, only the three type keys)."""
    if form_type_of(records._name, records.env.context) or not (options or {}).get('action_id'):
        return records
    try:
        action = records.env['ir.actions.act_window'].sudo().browse(int(options['action_id'])).exists()
    except (TypeError, ValueError):
        return records
    if not action or action.res_model != records._name or not action.context:
        return records
    try:
        extra = safe_eval(action.context, {
            'uid': records.env.uid, 'context': {}, 'active_id': False, 'active_ids': [], 'active_model': False,
            'allowed_company_ids': records.env.companies.ids, 'current_company_id': records.env.company.id})
    except Exception:  # noqa: BLE001 - an action context we cannot read gives no type, never an error
        return records
    keys = ('default_move_type', 'default_partner_type', 'default_payment_type')
    found = {k: extra[k] for k in keys if isinstance(extra, dict) and k in extra}
    return records.with_context(**found) if found else records


def _cache_key(records, key, view_type, options=None):
    if view_type != 'form':
        return key
    records = _view_records(records, options)
    layout = _layout_of(records)
    return key + (records.env.company.id, form_type_of(records._name, records.env.context),
                  str(layout.write_date) if layout else '', bool(records.env.context.get('nc_layout_raw')))


def _defaults(records, values, fields_list):
    # NEW documents in the form only: never imports, API creates, copies or documents generated by another app
    # (Odoo's create() fills missing values through default_get too - flagged below)
    if records.env.context.get('nc_skip_layout_defaults'):
        return values
    layout = _layout_of(records)
    if layout:
        for item in layout.item_ids.filtered(lambda i: i.kind == 'field' and i.default_value):
            # a default given by the action / the user (context) wins; then the layout; then Odoo's own
            if item.name in fields_list and 'default_%s' % item.name not in records.env.context:
                try:
                    values[item.name] = item._nc_default_python()   # re-validated now: record still valid?
                except ValidationError:
                    continue
    return values


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return _cache_key(self, super()._get_view_cache_key(view_id, view_type, **options), view_type, options)

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            layout = _layout_of(_view_records(self, options))
            if layout:
                arch = apply_layout(self.env, self._name, arch, layout)
        return arch, view

    @api.model
    def default_get(self, fields_list):
        return _defaults(self, super().default_get(fields_list), fields_list)

    @api.model
    def _add_missing_default_values(self, values):
        skip = self.with_context(nc_skip_layout_defaults=True)
        return super(AccountMove, skip)._add_missing_default_values(values)


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type='form', **options):
        return _cache_key(self, super()._get_view_cache_key(view_id, view_type, **options), view_type, options)

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'form':
            layout = _layout_of(_view_records(self, options))
            if layout:
                arch = apply_layout(self.env, self._name, arch, layout)
        return arch, view

    @api.model
    def default_get(self, fields_list):
        return _defaults(self, super().default_get(fields_list), fields_list)

    @api.model
    def _add_missing_default_values(self, values):
        skip = self.with_context(nc_skip_layout_defaults=True)
        return super(AccountPayment, skip)._add_missing_default_values(values)
