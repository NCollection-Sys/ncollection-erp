# -*- coding: utf-8 -*-
"""REQ-006 F.2: document-level charges and discounts on quotations, sales orders, RFQs and purchase orders.

THE RULE (owner decision, 2026-12-22): a charge of an order is its OWN ORDER LINE, quantity 1. The definitions are the
invoice's (``ncollection.invoice.adjustment.type``: one place, Accounting > Configuration) and so is the calculation
(``adjustment_math``). Because it is a line, Odoo's own bookkeeping keeps it from being invoiced twice: its invoiced
quantity can never pass its ordered quantity.

WHAT IS INVOICED WHEN (``_nc_charge_qty_to_invoice``)
  * "With the first invoice, then only what is left" (charges, default): the first invoice that bills a product carries
    the whole charge. If the user lowers it there (0.4 instead of 1), the next invoice proposes the 0.6 left. A charge
    is never proposed before a product is.
  * "In proportion to the products invoiced" (always for a discount, a choice for a charge): the part follows the value
    of the products billed, rounded DOWN to the quantity precision; the invoice completing the order takes the rest.
  * The money is exact: a part's price is corrected by the cent needed for all parts to add up to the charge.
  * A cancelled invoice or a credit note gives its part back, which is then proposed again.

WHAT CAN CHANGE
  * Percentages follow the order's lines while nothing of it is invoiced. Once a part is invoiced, the amount is
    final: re-pricing it would make the earlier invoice wrong.
  * The charge is edited with the Charges & Discounts button; a hand-typed price on its line is refused.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_is_zero, float_round

from . import adjustment_math

_SYNC = 'nc_charge_sync'
NC_INTERNAL = object()        # what the context key must BE: a client can send the key, never this object
# what the user never types on a charge line: the calculation owns it
_CHARGE_OWNED = {'price_unit', 'technical_price_unit', 'discount', 'nc_amount', 'nc_total_incl', 'nc_discount_mode',
                 'nc_discount_fixed', 'nc_discount_amount', 'price_subtotal', 'price_total'}
_CHARGE_FIXED = {'product_id', 'product_uom_id', 'product_template_id', 'nc_charge_type_id'}


class NcOrderChargeLine(models.AbstractModel):
    """On ``sale.order.line`` / ``purchase.order.line``, after ``nc.order.line.pricing.mixin``."""
    _name = 'nc.order.charge.line.mixin'
    _description = 'Order line that is a charge or discount of the document'

    nc_charge_type_id = fields.Many2one(
        'ncollection.invoice.adjustment.type', string='Charge / discount', readonly=True, copy=True,
        ondelete='restrict', index='btree_not_null')
    nc_charge_value = fields.Float(
        string='Charge value', digits=(16, 4), readonly=True, copy=True,
        help="An amount, or a percentage when the definition is a percentage.")

    # ------------------------------------------------------------------ hooks
    def _nc_invoice_reach(self):
        """The quantity of this PRODUCT line that is billed once everything billable now is billed."""
        raise NotImplementedError

    def _nc_unit_digits(self):
        return self.env['decimal.precision'].precision_get('Product Unit')

    # ------------------------------------------------------------------ what is left to invoice
    def _nc_charge_prorata(self):
        type_ = self.nc_charge_type_id.sudo()
        return type_.kind == 'discount' or type_.order_invoicing == 'prorata'

    def _nc_goods_fraction(self, reach):
        """(value share of the order's products that ``reach(line)`` covers, True when anything is covered)."""
        goods = self.order_id._nc_charge_goods()
        goods = goods.filtered(lambda line: line._nc_qty())
        if len(self.order_id._nc_charge_lines().filtered(
                lambda line: line.nc_charge_type_id == self.nc_charge_type_id)) > 1:
            # split over the taxes of the products: each part goes with the products of ITS tax, so an invoice never
            # carries a discount under a tax none of its products has
            key = adjustment_math.tax_key(self.tax_ids)
            goods = goods.filtered(lambda line: adjustment_math.tax_key(line.tax_ids) == key) or goods
        if not goods:
            return 1.0, True
        values = {line: abs(line.price_subtotal) for line in goods}
        if not any(values.values()):
            values = dict.fromkeys(goods, 1.0)          # free products: by line
        done, touched = 0.0, False
        for line in goods:
            part = min(max(reach(line) / line._nc_qty(), 0.0), 1.0)
            touched = touched or part > 0
            done += values[line] * part
        return min(done / sum(values.values()), 1.0), touched

    def _nc_charge_part(self, fraction):
        """The quantity of this charge that ``fraction`` of the order carries (rounded down, the last part takes the
        rest). A lowered quantity is a ceiling: lowering it to what is invoiced stops the rest and credits nothing."""
        ordered = self._nc_qty()
        if float_compare(fraction, 1.0, precision_digits=9) >= 0:
            return ordered
        digits = self._nc_unit_digits()
        # 1e-9: 0.29 stored as 0.28999999999999998 is still 0.29
        return min(ordered, float_round(fraction + 1e-9, precision_digits=digits, rounding_method='DOWN'))

    def _nc_charge_qty_to_invoice(self):
        self.ensure_one()
        fraction, touched = self._nc_goods_fraction(lambda line: line._nc_invoice_reach())
        if self._nc_charge_prorata():
            target = self._nc_charge_part(fraction)
            if not any(line._nc_invoice_reach() < line.qty_invoiced for line in self.order_id._nc_charge_goods()):
                # more products ordered later make the share smaller; only returned products give money back
                target = max(target, self.qty_invoiced)
        elif touched or any(line.qty_invoiced for line in self.order_id._nc_charge_goods()):
            target = self._nc_qty()
        else:
            target = self.qty_invoiced
        return float_round(target - self.qty_invoiced, precision_digits=self._nc_unit_digits())

    # ------------------------------------------------------------------ the invoice line
    def _nc_charge_price(self, quantity, others, sign=1.0, currency=None):
        """The price of a part: the order line's own, corrected by the cent(s) that make all parts add up exactly."""
        self.ensure_one()
        price, order_currency = self.price_unit, self.currency_id
        included = self.tax_ids.filtered('price_include')
        if not quantity or (currency and currency != order_currency):
            return price
        prior_qty = prior_money = 0.0
        count = 1
        for inv_line in others:
            move = inv_line.move_id
            if move.state == 'cancel' or inv_line.display_type != 'product':
                continue
            if inv_line.currency_id != order_currency:
                return price
            side = -1.0 if move.move_type in ('out_refund', 'in_refund') else 1.0
            prior_qty += side * inv_line.quantity
            prior_money += side * (inv_line.price_subtotal if included else order_currency.round(
                inv_line.quantity * inv_line.price_unit))
            count += 1
        if included:
            return self._nc_charge_price_included(sign * quantity, prior_qty, prior_money, count)
        due = order_currency.round(price * (prior_qty + sign * quantity)) - prior_money
        if abs(due - price * sign * quantity) > count * order_currency.rounding + 1e-9:
            return price            # an earlier invoice was re-priced on purpose: not a rounding remainder
        digits = self.env['decimal.precision'].precision_get('Product Price')
        corrected = float_round(due / (sign * quantity), precision_digits=digits)
        same = order_currency.round(price * quantity) == order_currency.round(corrected * quantity)
        return price if same else corrected

    def _nc_charge_price_included(self, quantity, prior_qty, prior_money, count):
        """The same with taxes included in the price: the TAX-EXCLUDED parts must add up exactly."""
        currency, price = self.currency_id, self.price_unit

        def excluded(unit_price, qty):
            return currency.round(self.tax_ids.compute_all(
                unit_price, currency=currency, quantity=qty)['total_excluded'])

        unit = excluded(price, 1.0)
        due = currency.round(unit * (prior_qty + quantity)) - prior_money
        if abs(due - unit * quantity) > count * currency.rounding + 1e-9 or not currency.compare_amounts(
                excluded(price, quantity), due):
            return price
        digits = self.env['decimal.precision'].precision_get('Product Price')
        near = float_round(adjustment_math.price_for_amount(self.tax_ids, due, currency) / quantity,
                           precision_digits=digits)
        for steps in (0, 1, -1, 2, -2, 3, -3):
            candidate = float_round(near + steps * 10 ** -digits, precision_digits=digits)
            if not currency.compare_amounts(excluded(candidate, quantity), due):
                return candidate
        return price

    def _nc_charge_invoice_vals(self, vals, sign=1.0, currency=None):
        """Complete the invoice line Odoo prepared for a charge: its account, its exact price, its link."""
        self.ensure_one()
        type_ = self.nc_charge_type_id.sudo()
        vals.update({
            'account_id': type_.account_id.id,
            'nc_order_charge_type_id': type_.id,
            'nc_order_charge_follows': self._nc_charge_prorata(),
        })
        if not currency or currency == self.currency_id:
            vals['price_unit'] = self._nc_charge_price(vals.get('quantity') or 0.0, self.invoice_lines, sign)
        return vals

    def _nc_charge_followed_vals(self, inv_line):
        """New quantity / price of ``inv_line`` (a draft) after its product lines changed, or None when unchanged."""
        self.ensure_one()
        digits = self._nc_unit_digits()
        sign = -1.0 if inv_line.move_id.move_type in ('out_refund', 'in_refund') else 1.0
        fraction, _touched = self._nc_goods_fraction(lambda line: line.qty_invoiced)
        others = self.qty_invoiced - sign * inv_line.quantity
        quantity = float_round(sign * (self._nc_charge_part(fraction) - others), precision_digits=digits)
        if quantity * inv_line.quantity < 0:
            quantity = 0.0
        price = self._nc_charge_price(quantity, self.invoice_lines - inv_line, sign, inv_line.currency_id)
        if inv_line.currency_id != self.currency_id or not quantity:
            price = inv_line.price_unit
        if not float_compare(quantity, inv_line.quantity, precision_digits=digits) \
                and not float_compare(price, inv_line.price_unit, precision_digits=6):
            return None
        return {'quantity': quantity, 'price_unit': price}

    def _nc_charge_untouched(self, inv_line):
        """True when a NEW invoice line still carries exactly what the order proposed (nothing typed over it)."""
        self.ensure_one()
        proposed = self._nc_charge_qty_to_invoice() + inv_line.quantity
        price = self._nc_charge_price(inv_line.quantity, self.invoice_lines - inv_line, 1.0, inv_line.currency_id)
        return inv_line.currency_id == self.currency_id \
            and not float_compare(proposed, inv_line.quantity, precision_digits=self._nc_unit_digits()) \
            and not float_compare(price, inv_line.price_unit, precision_digits=6)

    # ------------------------------------------------------------------ guards
    def _nc_charge_locked(self):
        """True once any part is on a document that is not cancelled: the amount is then final."""
        return any(line.move_id.state != 'cancel' for line in self.sudo().invoice_lines)

    def _nc_charge_write_vals(self, vals):
        """``vals`` a user may write on these CHARGE lines. The form sends calculated figures back when the order is
        saved: those are left out, the calculation books its own. A figure typed by hand is refused."""
        if self.env.context.get(_SYNC) is NC_INTERNAL:
            return vals
        for name in _CHARGE_FIXED & set(vals):
            if any(self._fields[name].convert_to_write(line[name], line) != vals[name] for line in self):
                raise UserError(self.env._(
                    "This line is a charge or discount of the document. Change it with Charges & Discounts."))
        if 'nc_charge_value' in vals and any(
                line._nc_charge_locked() and float_compare(vals['nc_charge_value'] or 0.0, line.nc_charge_value,
                                                           precision_digits=4) for line in self):
            raise UserError(self.env._("This charge or discount is already on an invoice, so its value is final."))
        if self.env.context.get('nc_charge_form_save') is not NC_INTERNAL:
            for name in _CHARGE_OWNED & set(vals):
                if self._fields[name].type in ('float', 'monetary') and any(
                        float_compare(vals[name] or 0.0, line[name] or 0.0, precision_digits=6) for line in self):
                    raise UserError(self.env._(
                        "This line is a charge or discount of the document. Change its value with Charges & "
                        "Discounts."))
        return {key: value for key, value in vals.items() if key not in _CHARGE_OWNED}

    @api.constrains('nc_charge_type_id', 'nc_charge_value', 'product_id')
    def _check_nc_charge(self):
        for line in self.filtered('nc_charge_type_id'):
            type_, order = line.nc_charge_type_id.sudo(), line.order_id
            if type_.company_id != order.company_id or not type_._nc_applies_to_side(order._nc_charge_side()):
                raise ValidationError(self.env._(
                    "\"%s\" is not available for this kind of document or company.", type_.name))
            if line.product_id != type_.nc_order_product_id:
                raise ValidationError(self.env._("The line of \"%s\" does not have its own product.", type_.name))
            if line.nc_charge_value < 0:
                raise ValidationError(self.env._(
                    "The value of \"%s\" cannot be negative: choose Charge or Discount instead.", type_.name))
            if type_.value_mode == 'percent' and line.nc_charge_value > 100:
                raise ValidationError(self.env._("A percentage cannot exceed 100."))

    def _nc_check_charge_quantity(self):
        digits = self._nc_unit_digits()
        for line in self.filtered('nc_charge_type_id'):
            quantity = line._nc_qty()
            if float_compare(quantity, 0.0, precision_digits=digits) < 0 \
                    or float_compare(quantity, 1.0, precision_digits=digits) > 0:
                raise ValidationError(self.env._(
                    "The quantity of \"%s\" is between 0 and 1: 1 is the whole charge, 0 cancels it.", line.name))
            if float_compare(quantity, line.qty_invoiced, precision_digits=digits) < 0:
                raise ValidationError(self.env._(
                    "%(done)s of \"%(charge)s\" is already invoiced: the quantity cannot be lower.",
                    done=line.qty_invoiced, charge=line.name))

    def _nc_write_charges(self, vals, write):
        """``write(lines, vals)`` with the charge lines guarded, then the charges of the orders calculated again."""
        charges = self.filtered('nc_charge_type_id')
        result = True
        if self - charges or not self:
            result = write(self - charges, vals)
        if charges:
            # "discount on all order lines" and the like: meant for the products; the charges are calculated from them
            theirs = {k: v for k, v in vals.items() if k not in _CHARGE_OWNED} if self - charges else vals
            own = charges._nc_charge_write_vals(theirs)
            if own:
                result = write(charges, own)
        if self._nc_charge_triggers() & set(vals):
            self._nc_sync_order_charges()
        return result

    def copy_data(self, default=None):
        """The copy is a new document: a charge lowered to what THIS order had invoiced is whole again there."""
        result = super().copy_data(default=default)
        name = self._nc_qty_field()
        for line, vals in zip(self, result):
            if line.nc_charge_type_id and name not in (default or {}) and vals.get(name):
                vals[name] = 1.0
        return result

    def _nc_sync_order_charges(self):
        context = self.env.context
        if context.get(_SYNC) is not NC_INTERNAL and context.get('nc_charge_form_save') is not NC_INTERNAL:
            self.order_id._nc_sync_charges()

    @api.model
    def _nc_charge_triggers(self):
        return {self._nc_qty_field(), 'price_unit', 'discount', 'tax_ids', 'product_id', 'nc_discount_fixed',
                'nc_discount_mode', 'nc_discount_amount', 'nc_amount', 'nc_total_incl', 'nc_charge_value', 'order_id',
                'display_type'}


class NcOrderCharges(models.AbstractModel):
    """On ``sale.order`` / ``purchase.order``."""
    _name = 'nc.order.charges.mixin'
    _description = 'Charges and discounts of an order'

    def _nc_charge_side(self):
        """'customer' or 'vendor'."""
        raise NotImplementedError

    def _nc_charge_line_vals(self):
        """Extra values a new charge line needs on this document."""
        return {}

    def _nc_write_with_charges(self, vals, write):
        """An order saved with its lines: the charges are calculated once, after the last line."""
        if self.env.context.get(_SYNC) is NC_INTERNAL or not {'order_line', 'fiscal_position_id'} & set(vals):
            return write(self, vals)
        result = write(self.with_context(nc_charge_form_save=NC_INTERNAL), vals)
        self._nc_sync_charges()
        return result

    def _nc_charge_unlink_ok(self):
        """Lines of a confirmed order cannot be deleted: a removed charge goes to quantity 0 there."""
        raise NotImplementedError

    def _nc_charge_lines(self):
        return self.order_line.filtered('nc_charge_type_id')

    def _nc_charge_goods(self):
        return self.order_line.filtered(lambda line: line._nc_is_product_line() and not line.is_downpayment)

    # ------------------------------------------------------------------ the calculation
    def _nc_charge_groups(self):
        """[(definition, its lines)] in display order."""
        lines = self._nc_charge_lines()
        types = lines.nc_charge_type_id.sudo().sorted(lambda t: (t.sequence, t.id))
        return [(type_, lines.filtered(lambda line, type_=type_: line.nc_charge_type_id.id == type_.id))
                for type_ in types]

    def _nc_charge_plan(self):
        """[(definition, lines, value, final, [(taxes, signed unit price)])] from the lines as they are now."""
        self.ensure_one()
        currency = self.currency_id or self.company_id.currency_id
        goods = self._nc_charge_goods()
        rows, meta = [], []
        for type_, lines in self._nc_charge_groups():
            final = lines._nc_charge_locked()
            live = lines.filtered(lambda line: line._nc_qty())
            rows.append({
                'key': type_.id, 'kind': type_.kind, 'value_mode': type_.value_mode,
                'value': lines[:1].nc_charge_value if live else 0.0, 'basis': type_.basis,
                'booked': abs(sum(lines.mapped('price_subtotal'))) if final else None})
            meta.append((type_, lines, final))
        amounts = adjustment_math.charge_amounts(rows, sum(goods.mapped('price_subtotal')), currency)
        plan = []
        for type_, lines, final in meta:
            amount = amounts[type_.id]
            sign = -1.0 if type_.kind == 'discount' else 1.0
            mode = type_.tax_mode
            if mode == 'company':
                mode = 'none' if self.company_id.sudo().nc_discount_tax_timing == 'after_tax' else 'lines'
            if mode == 'none':
                parts = [(self.env['account.tax'], amount)]
            elif mode == 'lines':
                parts = adjustment_math.split_over_taxes(
                    goods, amount, currency, self._nc_charge_type_taxes(type_))
            else:
                # the taxes of the definition when added; the user may change them on the line afterwards
                parts = [(lines[:1].tax_ids if lines else self._nc_charge_type_taxes(type_), amount)]
            plan.append((type_, lines, final, [
                (taxes, adjustment_math.price_for_amount(taxes, sign * part, currency)) for taxes, part in parts]))
        return plan

    def _nc_charge_type_taxes(self, type_):
        """The definition's taxes for this document: its kind (sales / purchase) and its fiscal position."""
        use = 'sale' if self._nc_charge_side() == 'customer' else 'purchase'
        taxes = type_.sudo().tax_ids.filtered(lambda tax: tax.type_tax_use in (use, 'none'))
        return self.fiscal_position_id.map_tax(taxes)

    def _nc_new_charge_line_vals(self, type_, value, taxes, price):
        self.ensure_one()
        product = type_._nc_order_product()
        lang = self.partner_id.lang or self.env.lang
        line_model = self.env[self._fields['order_line'].comodel_name]
        return dict({
            'order_id': self.id, 'product_id': product.id, 'product_uom_id': product.uom_id.id,
            'name': type_.with_context(lang=lang).name, line_model._nc_qty_field(): 1.0, 'price_unit': price,
            'discount': 0.0, 'tax_ids': [(6, 0, taxes.ids)], 'nc_charge_type_id': type_.id, 'nc_charge_value': value,
            'analytic_distribution': type_.sudo().analytic_distribution or False,
            'sequence': 9000 + type_.sequence}, **self._nc_charge_line_vals())

    def _nc_sync_charges(self):
        """Book every charge of these orders as its line(s). No-op for an order without charges."""
        if self.env.context.get(_SYNC) is NC_INTERNAL:
            return
        for order in self.with_context(**{_SYNC: NC_INTERNAL}):
            if not order._nc_charge_lines() or order.locked or order.state == 'cancel':
                continue
            for type_, lines, final, parts in order._nc_charge_plan():
                if not final:
                    order._nc_book_charge(type_, lines, parts)
            # charges stay after the products, so they are never inside a section of the document
            others = order.order_line.filtered(lambda line: not line.nc_charge_type_id and not line.is_downpayment)
            last = max(others.mapped('sequence') or [0])
            for index, line in enumerate(order._nc_charge_lines().sorted(
                    lambda ln: (ln.nc_charge_type_id.sudo().sequence, ln.nc_charge_type_id.id, ln.id))):
                if line.sequence <= last + index:
                    line.sequence = last + index + 1

    def _nc_book_charge(self, type_, lines, parts):
        value = lines[:1].nc_charge_value
        quantity = max(line._nc_qty() for line in lines)
        existing = {}
        spare = lines.browse()
        for line in lines:
            key = adjustment_math.tax_key(line.tax_ids)
            if key in existing:
                spare |= line
            else:
                existing[key] = line
        wanted = {adjustment_math.tax_key(taxes): (taxes, price) for taxes, price in parts}
        for key in [key for key in existing if key not in wanted]:
            spare |= existing.pop(key)
        if not wanted:
            # nothing to charge now (no product yet, or value 0): the charge stays on the order, at zero
            keep, spare = spare[:1], spare[1:]
            keep.write({'price_unit': 0.0})
        for key, (taxes, price) in wanted.items():
            line = existing.get(key)
            if not line and spare:
                line, spare = spare[0], spare[1:]
            if not line:
                vals = self._nc_new_charge_line_vals(type_, value, taxes, price)
                vals[lines._nc_qty_field()] = quantity
                lines.create(vals)
                continue
            vals = {}
            if adjustment_math.tax_key(line.tax_ids) != key:
                vals['tax_ids'] = [(6, 0, taxes.ids)]
            if float_compare(line.price_unit, price, precision_digits=6):
                vals['price_unit'] = price
            if line.discount:
                vals['discount'] = 0.0
            if vals:
                line.write(vals)
        if spare:
            if self._nc_charge_unlink_ok():
                spare.unlink()
            else:
                spare.write({'price_unit': 0.0})

    def _nc_live_charges(self):
        """While the order is edited (nothing saved yet): the charges that exist follow the lines at once. A new tax
        group gets its line when the order is saved."""
        self.ensure_one()
        if not self._nc_charge_lines() or self.locked or self.state == 'cancel':
            return
        for _type, lines, final, parts in self._nc_charge_plan():
            if final:
                continue
            prices = {adjustment_math.tax_key(taxes): price for taxes, price in parts}
            for line in lines:
                price = prices.get(adjustment_math.tax_key(line.tax_ids), 0.0)
                if float_compare(line.price_unit, price, precision_digits=6):
                    line.price_unit = price

    # ------------------------------------------------------------------ the button
    def _nc_check_charges_editable(self):
        self.ensure_one()
        self.check_access('write')
        if self.locked or self.state == 'cancel':
            raise UserError(self.env._("Order %s is locked or cancelled. Unlock it first.", self.name or ''))

    def _nc_available_charge_types(self):
        self.ensure_one()
        types = self.env['ncollection.invoice.adjustment.type'].search([('company_id', '=', self.company_id.id)])
        side = self._nc_charge_side()
        offered = types.filtered(lambda type_: type_._nc_applies_to_side(side))
        return offered | self._nc_charge_lines().nc_charge_type_id

    def action_nc_charges(self):
        self._nc_check_charges_editable()
        wizard = self.env['ncollection.order.charges'].create({'res_model': self._name, 'res_id': self.id})
        return {'type': 'ir.actions.act_window', 'name': self.env._("Charges & Discounts"),
                'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form', 'target': 'new'}

    def _nc_set_charges(self, values):
        """``{definition: value, or None to take it off}``. Definitions that are not named are left as they are."""
        self._nc_check_charges_editable()
        sync = self.with_context(**{_SYNC: NC_INTERNAL})
        groups = {type_.id: lines for type_, lines in sync._nc_charge_groups()}
        for type_, value in values.items():
            lines = groups.get(type_.id, sync.order_line.browse())
            live = lines.filtered(lambda line: line._nc_qty())
            if value is None and not live:
                continue
            if live and value is not None and not float_compare(live[0].nc_charge_value, value, precision_digits=4):
                continue
            if lines and lines._nc_charge_locked():
                raise UserError(self.env._(
                    "\"%s\" is already on an invoice, so its value is final. To stop invoicing the rest, lower the "
                    "quantity of its line to what is invoiced; to charge more, add another charge.", type_.name))
            if value is None:
                if sync._nc_charge_unlink_ok():
                    lines.unlink()
                else:
                    lines.write({lines._nc_qty_field(): 0.0})
            elif lines:
                lines.write({'nc_charge_value': value, lines._nc_qty_field(): 1.0})
            else:
                taxes = self._nc_charge_type_taxes(type_) if type_.sudo().tax_mode == 'fixed' \
                    else self.env['account.tax']
                lines.create(sync._nc_new_charge_line_vals(type_, value, taxes, 0.0))
        self.invalidate_recordset(['order_line'])
        self._nc_sync_charges()
        return True

    # ------------------------------------------------------------------ totals and printing
    def _nc_add_charges_to_totals(self):
        """Total Discount includes the document discounts; Total After Discount is before the charges (as on the
        invoice: P - G)."""
        for order in self:
            given = -sum(line.price_subtotal for line in order._nc_charge_lines()
                         if line.nc_charge_type_id.sudo().kind == 'discount')
            if given:
                order.nc_total_discount += given
                order.nc_total_after_discount -= given
                order.nc_has_discount = not order.currency_id.is_zero(order.nc_total_discount)

    def _nc_report_charges(self):
        """The Charges & Discounts section of the printed order, one row per definition, from its lines."""
        self.ensure_one()
        rows = []
        for type_, lines in self._nc_charge_groups():
            live = lines.filtered(lambda line: line._nc_qty())
            if not live or float_is_zero(sum(live.mapped('price_total')),
                                         precision_rounding=self.currency_id.rounding or 0.01):
                continue
            rows.append({
                'name': type_.name, 'kind': type_.kind, 'value': live[0].nc_charge_value,
                'value_mode': type_.value_mode,
                'taxes': ', '.join(live.tax_ids.mapped(lambda tax: tax.invoice_label or tax.name)),
                'subtotal': sum(live.mapped('price_subtotal')), 'total': sum(live.mapped('price_total'))})
        return rows
