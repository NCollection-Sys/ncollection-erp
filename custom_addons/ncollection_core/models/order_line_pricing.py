# -*- coding: utf-8 -*-
"""REQ-006: the invoice-line pricing tools on quotation / order lines (sales and purchase).

The same definitions as ``ncollection_account_invoice_layout`` (docs/markdown/INVOICE_LAYOUT_AND_CALCULATIONS.md):

* gross = quantity x price_unit;  Disc.% = Odoo's ``discount``;  Discount = the same discount in money.
* mode ``percent``: Disc.% is the source.  mode ``amount``: the money discount (``nc_discount_fixed``) is the source,
  Disc.% is derived from it and the tax engine is fed the EXACT percentage, so the subtotal is gross - fixed
  to the cent.
* Amount (``price_subtotal``) and Total incl. Tax (``price_total``) can be typed: the unit price is solved with Odoo's
  own tax engine (two probes + a neighbour search under the engine's own rounding), never a second tax formula.

INVOICING (the financial rule, no new policy): an order line's money discount belongs to its full ordered quantity.
It is given cumulatively: after any invoice, bill, return or credit note the documents together carry
fixed x (net invoiced quantity / ordered quantity), rounded once, at most the whole discount. Each new line receives
the difference to what the earlier ones already carry, so the shares always add up to the order's discount exactly, a
return gives back its own share, and no line gets a discount against its own direction or above its own value.
Changing the quantity of a DRAFT invoice line that came from an order takes the share of the new quantity
(ncollection_account_invoice_layout); a discount the user typed on the invoice is left alone.

LOCKED / CANCELLED orders are not re-priced here (the same refusal as a posted invoice).

The concrete models (``sale.order.line``, ``purchase.order.line``) live in the bridges that depend on sale / purchase;
this abstract model only needs ``account.tax`` at run time.
"""

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round

_SEARCH_RADIUS = 3
_PROBE_SPAN = 10000.0
_PRICING_KEYS = {'nc_discount_mode', 'nc_discount_amount', 'nc_discount_fixed'}


class NcOrderLinePricing(models.AbstractModel):
    _name = 'nc.order.line.pricing.mixin'
    _description = 'Order line pricing tools (money discount, editable Amount / Total)'

    nc_discount_mode = fields.Selection(
        [('percent', 'Percentage'), ('amount', 'Fixed amount')],
        string='Discount mode', default='percent', required=True, copy=True,
        help="Which of Disc.% and Discount the user entered. The other one is derived from it.")
    nc_placeholder = fields.Boolean(
        store=False, string='Untouched default line',
        help="A default empty line nobody typed into: it is discarded when the document is saved.")
    # The Monetary / related fields (nc_discount_fixed, nc_discount_amount, nc_amount, nc_total_incl,
    # nc_product_image) are declared on the concrete models (pricing_fields() below): a Monetary field on an abstract
    # model needs its own currency_id, which would shadow the order line's related one.

    # ------------------------------------------------------------------ hooks for the concrete models
    def _nc_qty(self):
        raise NotImplementedError

    def _nc_qty_field(self):
        raise NotImplementedError

    def _nc_is_product_line(self):
        self.ensure_one()
        return not self.display_type

    def _nc_gross(self, quantity=None, price=None):
        self.ensure_one()
        quantity = self._nc_qty() if quantity is None else quantity
        price = self.price_unit if price is None else price
        return quantity * price

    def _nc_exact_percent(self, quantity=None, price=None):
        gross = self._nc_gross(quantity, price)
        return self.nc_discount_fixed / gross * 100.0 if gross else 0.0

    def _nc_rounding(self):
        return self.currency_id.rounding if self.currency_id else 0.01

    def _nc_refuse_locked(self):
        for line in self:
            order = line.order_id
            if order and (order.locked or order.state == 'cancel'):
                raise UserError(self.env._(
                    "Order %s is locked or cancelled, so its lines cannot be re-priced. Unlock it first.",
                    order.name or ''))

    # ------------------------------------------------------------------ discount money <-> percentage
    @api.depends('nc_discount_mode', 'nc_discount_fixed', 'discount', 'price_unit', 'currency_id')
    def _compute_nc_discount_amount(self):
        for line in self:
            if line.nc_discount_mode == 'amount':
                amount = line.nc_discount_fixed
            else:
                amount = line._nc_gross() * line.discount / 100.0
            line.nc_discount_amount = line.currency_id.round(amount) if line.currency_id else amount

    def _inverse_nc_discount_amount(self):
        for line in self:
            if not line._nc_is_product_line():
                continue
            amount = line.nc_discount_amount
            if line.nc_discount_mode == 'percent':
                derived = line._nc_gross() * line.discount / 100.0
                if float_compare(amount, derived, precision_rounding=line._nc_rounding()) == 0:
                    continue  # the client echoing the derived value, not a typed fixed discount
            line._nc_refuse_locked()
            line.write({'nc_discount_mode': 'amount', 'nc_discount_fixed': amount})

    @api.onchange('nc_discount_amount')
    def _onchange_nc_discount_amount(self):
        for line in self:
            if not line._nc_is_product_line():
                continue
            typed = line.nc_discount_amount
            if line.nc_discount_mode == 'percent':
                derived = line._nc_gross() * line.discount / 100.0
                if float_compare(typed, derived, precision_rounding=line._nc_rounding()) == 0:
                    continue
            line.nc_discount_fixed = typed
            line.nc_discount_mode = 'amount'
            line.discount = line._nc_exact_percent()

    @api.onchange('discount')
    def _onchange_nc_discount_percent(self):
        digits = self.env['decimal.precision'].precision_get('Discount')
        for line in self:
            if not line._nc_is_product_line() or line.nc_discount_mode != 'amount':
                continue
            if float_compare(line.discount, line._nc_exact_percent(), precision_digits=digits) == 0:
                continue  # Disc.% merely followed the fixed amount
            line.nc_discount_mode = 'percent'
            line.nc_discount_fixed = 0.0

    @api.constrains('nc_discount_mode', 'nc_discount_fixed', 'price_unit')
    def _check_nc_discount_fixed(self):
        for line in self:
            if not line._nc_is_product_line() or line.nc_discount_mode != 'amount':
                continue
            gross, fixed = line._nc_gross(), line.nc_discount_fixed
            rounding = line._nc_rounding()
            if float_is_zero(fixed, precision_rounding=rounding):
                continue
            if not line._nc_qty():
                continue  # a line brought down to zero is worth nothing and gives nothing
            if fixed * gross < 0 or abs(fixed) > abs(gross) + rounding:
                raise ValidationError(self.env._(
                    "The discount of %(fixed)s on line \"%(line)s\" is more than the line's value of %(gross)s "
                    "(quantity x price) or has the opposite sign.",
                    fixed=fixed, line=line.name or '', gross=gross))

    def _nc_pricing_prepare_vals(self, vals):
        """A typed Disc.% (without pricing keys) means percentage mode; quantity / price changes on a fixed line
        re-derive Disc.%."""
        if self.env.context.get('nc_pricing_sync'):
            return vals
        if 'discount' in vals and not _PRICING_KEYS & set(vals):
            digits = self.env['decimal.precision'].precision_get('Discount')
            followed = all(
                line.nc_discount_mode == 'amount' and float_compare(
                    vals['discount'], line._nc_exact_percent(vals.get(line._nc_qty_field()),
                                                             vals.get('price_unit')),
                    precision_digits=digits) == 0
                for line in self) if self else False
            if not followed:
                vals = dict(vals, nc_discount_mode='percent', nc_discount_fixed=0.0)
        return vals

    def _nc_rederive_discount(self):
        for line in self:
            if line.nc_discount_mode == 'amount' and line._nc_is_product_line():
                exact = line._nc_exact_percent()
                digits = self.env['decimal.precision'].precision_get('Discount')
                if float_compare(line.discount, exact, precision_digits=digits):
                    line.with_context(nc_pricing_sync=True).write({'discount': exact})

    # ------------------------------------------------------------------ tax engine: exact percentage
    def _nc_base_line_exact(self, base_line):
        if self.nc_discount_mode == 'amount' and self._nc_is_product_line():
            base_line['discount'] = self._nc_exact_percent()
        return base_line

    # ------------------------------------------------------------------ Amount / Total incl. Tax
    @api.depends('price_subtotal', 'price_total')
    def _compute_nc_amounts(self):
        for line in self:
            line.nc_amount = line.price_subtotal
            line.nc_total_incl = line.price_total

    def _inverse_nc_amount(self):
        self._nc_apply_target('amount')

    def _inverse_nc_total_incl(self):
        self._nc_apply_target('total')

    @api.onchange('nc_amount')
    def _onchange_nc_amount(self):
        return self._nc_onchange_target('amount')

    @api.onchange('nc_total_incl')
    def _onchange_nc_total_incl(self):
        return self._nc_onchange_target('total')

    def _nc_probe(self, price, rounded=False):
        self.ensure_one()
        tax_engine = self.env['account.tax']
        company = self.company_id or self.env.company
        base_line = self._prepare_base_line_for_taxes_computation()
        base_line['price_unit'] = price
        if self.nc_discount_mode == 'amount':
            gross = self._nc_qty() * price
            base_line['discount'] = self.nc_discount_fixed / gross * 100.0 if gross else 0.0
        tax_engine._add_tax_details_in_base_line(base_line, company)
        details = base_line['tax_details']
        if rounded:
            tax_engine._round_base_lines_tax_details([base_line], company)
            return details['total_excluded_currency'], details['total_included_currency']
        return details['raw_total_excluded_currency'], details['raw_total_included_currency']

    def _nc_solve_price(self, kind, target):
        self.ensure_one()
        index = 0 if kind == 'amount' else 1
        if not self._nc_qty():
            raise UserError(self.env._(
                "The quantity of \"%s\" is zero, so no unit price can produce a total.", self.name or ''))
        first, second = self._nc_probe(1.0)[index], self._nc_probe(1.0 + _PROBE_SPAN)[index]
        slope = (second - first) / _PROBE_SPAN
        if float_is_zero(slope, precision_digits=9):
            raise UserError(self.env._(
                "The unit price of \"%s\" has no effect on its total (a 100%% discount, or a fixed tax only), "
                "so the requested figure cannot be reached.", self.name or ''))
        digits = self.env['decimal.precision'].precision_get('Product Price')
        step = 10.0 ** -digits
        exact_price = 1.0 + (target - first) / slope
        for _step in range(3):
            exact_price += (target - self._nc_probe(exact_price)[index]) / slope
        centre = float_round(exact_price, precision_digits=digits)
        best = None
        for offset in range(-_SEARCH_RADIUS, _SEARCH_RADIUS + 1):
            candidate = float_round(centre + offset * step, precision_digits=digits)
            achieved = self._nc_probe(candidate, rounded=True)[index]
            key = (abs(achieved - target), abs(candidate - self.price_unit), abs(candidate - exact_price))
            if best is None or key < best[0]:
                best = (key, candidate, achieved)
        _key, price, achieved = best
        return price, achieved, float_is_zero(achieved - target, precision_rounding=self._nc_rounding())

    def _nc_apply_target(self, kind):
        for line in self:
            if not line._nc_is_product_line():
                continue
            target = line.nc_amount if kind == 'amount' else line.nc_total_incl
            current = line.price_subtotal if kind == 'amount' else line.price_total
            if float_is_zero(target - current, precision_rounding=line._nc_rounding()):
                continue
            line._nc_refuse_locked()
            price, _achieved, _exact = line._nc_solve_price(kind, target)
            line.price_unit = price

    def _nc_onchange_target(self, kind):
        warning = None
        for line in self:
            if not line._nc_is_product_line():
                continue
            target = line.nc_amount if kind == 'amount' else line.nc_total_incl
            current = line.price_subtotal if kind == 'amount' else line.price_total
            if float_is_zero(target - current, precision_rounding=line._nc_rounding()):
                continue
            try:
                price, achieved, exact = line._nc_solve_price(kind, target)
            except UserError as error:
                warning = {'title': self.env._("Cannot reach this figure"), 'message': str(error)}
                continue
            line.price_unit = price
            if not exact:
                warning = {'title': self.env._("Closest figure used"), 'message': self.env._(
                    "No unit price at the current price precision gives exactly %(target)s. The closest, "
                    "%(achieved)s, was used (unit price %(price)s).",
                    target=target, achieved=achieved, price=price)}
        return {'warning': warning} if warning else None

    # ------------------------------------------------------------------ invoicing: share of the money discount
    def _nc_invoice_discount_share(self, quantity, prior_invoice_lines):
        """The money discount (order currency) an invoice line for ``quantity`` of this order line carries, or None
        when the line has no money discount. ``quantity`` is in the order line's unit and SIGNED: a return is negative
        and gives back its share, whatever the document that carries it."""
        self.ensure_one()
        ordered = self._nc_qty()
        if self.nc_discount_mode != 'amount' or not self._nc_is_product_line() or not ordered:
            return None
        currency = self.currency_id or self.env.company.currency_id
        side = 1.0 if self.nc_discount_fixed >= 0 else -1.0
        prior_qty = prior_fixed = 0.0
        for inv_line in prior_invoice_lines:
            move = inv_line.move_id
            if move.state == 'cancel' or inv_line.display_type != 'product':
                continue
            sign = -1.0 if move.move_type in ('out_refund', 'in_refund') else 1.0
            qty = inv_line.quantity
            if inv_line.product_uom_id and self.product_uom_id and inv_line.product_uom_id != self.product_uom_id:
                qty = inv_line.product_uom_id._compute_quantity(qty, self.product_uom_id, round=False)
            prior_qty += sign * qty
            if 'nc_discount_fixed' in inv_line._fields and inv_line.nc_discount_mode == 'amount':
                given = inv_line.nc_discount_fixed
            else:
                given = inv_line.quantity * inv_line.price_unit * inv_line.discount / 100.0
            if inv_line.currency_id and inv_line.currency_id != currency:
                given = inv_line.currency_id._convert(
                    given, currency, move.company_id, move.invoice_date or move.date or fields.Date.today())
            prior_fixed += sign * given
        reached = min(max((prior_qty + quantity) / ordered, 0.0), 1.0)
        share = currency.round(abs(self.nc_discount_fixed) * reached - prior_fixed * side)
        # never against the direction of this line, never more than the line is worth
        limit = currency.round(abs(quantity * self.price_unit))
        share = min(max(share, 0.0), limit) if quantity * ordered > 0 else max(min(share, 0.0), -limit)
        return share * side

    def _nc_share_for_invoice_line(self, inv_line, quantity):
        """The share (invoice currency, the invoice line's own sign) this order line gives ``inv_line`` when its
        quantity is ``quantity``."""
        self.ensure_one()
        move = inv_line.move_id
        sign = -1.0 if move.move_type in ('out_refund', 'in_refund') else 1.0
        if inv_line.product_uom_id and self.product_uom_id and inv_line.product_uom_id != self.product_uom_id:
            quantity = inv_line.product_uom_id._compute_quantity(quantity, self.product_uom_id, round=False)
        share = self._nc_invoice_discount_share(sign * quantity, self.invoice_lines - inv_line)
        if share is None:
            return None
        if inv_line.currency_id and self.currency_id and inv_line.currency_id != self.currency_id:
            share = self.currency_id._convert(
                share, inv_line.currency_id, move.company_id, move.invoice_date or move.date or fields.Date.today())
        return sign * share

    def _nc_share_vals(self, share, quantity, price_unit):
        """``share`` as invoice line values: money with the invoice layout module, otherwise the exact percentage."""
        if 'nc_discount_fixed' in self.env['account.move.line']._fields:
            return {'nc_discount_mode': 'amount', 'nc_discount_fixed': share, 'nc_discount_from_order': True}
        gross = quantity * price_unit
        return {'discount': share / gross * 100.0 if gross else 0.0}


class NcOrderDiscountTotals(models.AbstractModel):
    """Total Discount / Total After Discount above Untaxed Amount on a quotation / order (REQ-006 A4), the same
    definitions as the invoice: the tax-excluded total the product lines would have without any discount, minus what
    they total; and that discounted total."""
    _name = 'nc.order.discount.totals.mixin'
    _description = 'Order discount totals'

    # fields: discount_totals_fields() below, declared on the concrete order (it owns currency_id)

    @api.depends('order_line.price_subtotal', 'order_line.discount', 'order_line.price_unit', 'currency_id')
    def _compute_nc_discount_totals(self):
        tax_engine = self.env['account.tax']
        for order in self:
            undiscounted = after = 0.0
            company = order.company_id or self.env.company
            for line in order.order_line:
                if not line._nc_is_product_line():
                    continue
                after += line.price_subtotal
                base_line = line._prepare_base_line_for_taxes_computation()
                base_line['discount'] = 0.0
                tax_engine._add_tax_details_in_base_line(base_line, company)
                tax_engine._round_base_lines_tax_details([base_line], company)
                undiscounted += base_line['tax_details']['total_excluded_currency']
            currency = order.currency_id
            discount = currency.round(undiscounted - after) if currency else undiscounted - after
            order.nc_total_discount = discount
            order.nc_total_after_discount = currency.round(after) if currency else after
            order.nc_has_discount = bool(currency and not currency.is_zero(discount))


def pricing_fields():
    """Fresh field objects for a concrete order line model (a field object cannot be shared between classes)."""
    return {
        'nc_discount_fixed': fields.Monetary(
            string='Fixed discount', currency_field='currency_id', copy=True,
            help="The discount in money for the whole line when the mode is Fixed amount."),
        'nc_discount_amount': fields.Monetary(
            string='Discount', currency_field='currency_id',
            compute='_compute_nc_discount_amount', inverse='_inverse_nc_discount_amount',
            help="The discount in money (quantity x price x Disc.%). Typing a value makes it a fixed discount."),
        'nc_amount': fields.Monetary(
            string='Amount', currency_field='currency_id',
            compute='_compute_nc_amounts', inverse='_inverse_nc_amount',
            help="Discounted, tax-excluded line total. Typing a value solves the unit price."),
        'nc_total_incl': fields.Monetary(
            string='Total incl. Tax', currency_field='currency_id',
            compute='_compute_nc_amounts', inverse='_inverse_nc_total_incl',
            help="Line total with tax. Typing a value solves the unit price."),
        'nc_product_image': fields.Image(related='product_id.image_128', string='Product Image', readonly=True),
    }


def discount_totals_fields():
    return {
        'nc_total_discount': fields.Monetary(
            string='Total Discount', currency_field='currency_id', compute='_compute_nc_discount_totals'),
        'nc_total_after_discount': fields.Monetary(
            string='Total After Discount', currency_field='currency_id', compute='_compute_nc_discount_totals'),
        'nc_has_discount': fields.Boolean(compute='_compute_nc_discount_totals'),
    }


NC_PRINT_TITLE_MAX = 60


class NcPrintTitleMixin(models.AbstractModel):
    """REQ-006 C7: the invoice's "Custom print title" (ncollection_account_core) on quotations / orders / RFQs / POs:
    one line printed instead of the stock heading; the document number still follows it. This document only."""
    _name = 'nc.print.title.mixin'
    _description = 'Custom print title of a document'

    nc_print_title_enabled = fields.Boolean(
        string='Custom print title', copy=False, default=False,
        help="Print the title below instead of the standard one on this document only.")
    nc_print_title = fields.Char(
        string='Custom title', copy=False,
        help="e.g. PROFORMA or عرض سعر. The document number is still printed after it.")

    @api.constrains('nc_print_title_enabled', 'nc_print_title')
    def _check_nc_print_title(self):
        for record in self:
            if not record.nc_print_title_enabled:
                continue
            title = (record.nc_print_title or '').strip()
            if not title:
                raise ValidationError(self.env._("Enter the custom print title, or switch the option off."))
            if len(title) > NC_PRINT_TITLE_MAX or '\n' in title or '\r' in title:
                raise ValidationError(self.env._(
                    "The custom print title must be one line of at most %(max)s characters.", max=NC_PRINT_TITLE_MAX))

    @api.onchange('nc_print_title_enabled')
    def _onchange_nc_print_title_enabled(self):
        if not self.nc_print_title_enabled:
            self.nc_print_title = False

    def _nc_document_title(self):
        self.ensure_one()
        title = (self.nc_print_title or '').strip()
        return title if self.nc_print_title_enabled and title else False
