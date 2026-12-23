# -*- coding: utf-8 -*-
"""The ONE calculation behind document-level charges and discounts, on invoices and on orders (REQ-006 F.2).

Pure functions over plain values: the invoice (``account_move.py``) and the orders (``order_charges.py``) call them, so
a quotation, its sales order, the invoice, an RFQ, the purchase order and the bill can never compute a charge two ways.
The order of calculation is documented in ``invoice_adjustment.py``.
"""


def tax_key(taxes):
    return tuple(sorted(taxes._origin.ids if hasattr(taxes, '_origin') else taxes.ids))


def charge_amounts(rows, basis, currency):
    """{key: money, always positive} for ``rows`` in their display order. ``basis`` = the tax-excluded product lines.

    A row is a dict: key, kind (charge / discount), value_mode (fixed / percent), value, basis (lines /
    lines_after_discount), and optionally ``booked``: the money of a row that is final and is not calculated again."""
    basis = currency.round(basis)
    amounts, discount_total = {}, 0.0
    for row in (r for r in rows if r['kind'] == 'discount'):
        if row.get('booked') is not None:
            amounts[row['key']] = row['booked']
        else:
            amount = row['value'] if row['value_mode'] == 'fixed' else basis * row['value'] / 100.0
            amounts[row['key']] = currency.round(min(amount, max(basis - discount_total, 0.0)))
        discount_total += amounts[row['key']]
    for row in (r for r in rows if r['kind'] == 'charge'):
        if row.get('booked') is not None:
            amounts[row['key']] = row['booked']
        elif row['value_mode'] == 'fixed':
            amounts[row['key']] = currency.round(row['value'])
        else:
            base = basis - discount_total if row['basis'] == 'lines_after_discount' else basis
            amounts[row['key']] = currency.round(base * row['value'] / 100.0)
    return amounts


def split_over_taxes(lines, amount, currency, fallback):
    """[(taxes, tax-excluded part)]: ``amount`` over the tax groups of ``lines``, pro rata to their subtotals; the
    rounding remainder goes to the largest group, so the parts always add up to the amount exactly."""
    groups = {}
    for line in lines:
        key = tax_key(line.tax_ids)
        taxes, subtotal = groups.get(key, (line.tax_ids, 0.0))
        groups[key] = (taxes, subtotal + line.price_subtotal)
    basis = sum(subtotal for _taxes, subtotal in groups.values())
    if not groups or currency.is_zero(basis):
        return [(fallback, amount)]
    ordered = sorted(groups.values(), key=lambda g: abs(g[1]), reverse=True)
    parts, allocated = [], 0.0
    for taxes, subtotal in ordered[1:]:
        part = currency.round(amount * subtotal / basis)
        parts.append((taxes, part))
        allocated += part
    parts.insert(0, (ordered[0][0], currency.round(amount - allocated)))
    return [(taxes, part) for taxes, part in parts if not currency.is_zero(part)]


def price_for_amount(taxes, amount, currency):
    """The unit price that books ``amount`` TAX-EXCLUDED with these taxes: a price-included tax is added on top."""
    taxes = taxes._origin if hasattr(taxes, '_origin') else taxes
    included = taxes.filtered('price_include')
    if not included:
        return amount
    result = taxes.compute_all(amount, currency=currency, quantity=1.0, handle_price_include=False)
    extra = sum(tax['amount'] for tax in result['taxes'] if tax['id'] in included.ids)
    return currency.round(amount + extra)
