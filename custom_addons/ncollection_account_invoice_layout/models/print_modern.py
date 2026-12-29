# -*- coding: utf-8 -*-
"""The invoice printed with the Modern document layout (``ncollection_branding.external_layout_nc_modern``).

Another BODY for the same document, chosen like any other layout in Configure Document Layout: the figures are the
booked ones the standard invoice prints (``tax_totals``, the lines of ``_get_move_lines_to_report``, the charges
section), and the same Print Settings decide what shows. Nothing is computed here that Odoo did not book."""
from odoo import models
from odoo.tools import float_repr, formatLang

LAYOUT = 'ncollection_branding.external_layout_nc_modern'
TEMPLATE = 'ncollection_account_invoice_layout.report_invoice_modern'
# where the tax on an invoice is called VAT (the GCC and Egypt); elsewhere the word is "Tax"
VAT_COUNTRIES = ('AE', 'SA', 'BH', 'OM', 'QA', 'KW', 'EG')


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _get_name_invoice_report(self):
        self.ensure_one()
        name = super()._get_name_invoice_report()
        if name.endswith('.report_einvoice_document'):      # the e-invoice's own copy (Settings > E-Invoicing)
            return name
        if self.company_id.sudo().external_report_layout_id.key == LAYOUT:
            return TEMPLATE
        return name

    def _nc_modern_invoice(self):
        """What the template needs besides the record: which columns print and the ready rows."""
        self.ensure_one()
        company = self.company_id.sudo()
        options = self.env['ncollection.document.type']._nc_print_options(self, company)
        hidden = set(options['hidden_cells'])
        products = self._get_move_lines_to_report().filtered(lambda line: line.display_type == 'product')
        columns = {
            'image': 'td_nc_product_image' not in hidden,
            'quantity': 'td_quantity' not in hidden,
            'price': 'td_price_unit' not in hidden,
            'discount': 'td_discount' not in hidden and any(line.discount for line in products),
            'taxes': 'td_taxes' not in hidden and any(line.tax_ids for line in products),
        }
        country = company.account_fiscal_country_id.code or company.country_id.code
        vat = country in VAT_COUNTRIES
        return {
            'options': options,
            'deep': options['modern']['deep'],
            'columns': columns,
            'span': 2 + columns['image'] + columns['quantity'] + columns['price'] + columns['discount']
            + 2 * columns['taxes'],
            'rows': self._nc_modern_rows(company.account_price_include == 'tax_included'),
            'is_vat': vat,
            'tax_invoice': vat and bool(options['modern']['trn']) and self.move_type in ('out_invoice', 'out_refund'),
            'partner_trn': self._nc_modern_partner_trn(),
            'rate': self._nc_modern_rate(company),
        }

    def _nc_modern_partner_trn(self):
        partner = self.partner_id
        return partner.vat or partner.commercial_partner_id.vat or (
            'nc_trn' in partner._fields and (partner.nc_trn or partner.commercial_partner_id.nc_trn)) or ''

    def _nc_modern_rate(self, company):
        """"1 USD = 3.6725 AED" on an invoice in a foreign currency, from the rate it was booked with."""
        if self.currency_id == company.currency_id or not self.invoice_currency_rate:
            return ''
        rate = float_repr(1 / self.invoice_currency_rate, 6).rstrip('0').rstrip('.')
        return '1 %s = %s %s' % (self.currency_id.name, rate, company.currency_id.name)

    def _nc_modern_rows(self, included):
        """The printed rows in order. A section whose composition or prices are collapsed prints Odoo's own summary of
        its lines (``_get_child_lines``)."""
        rows, number, inside = [], 0, False

        def money(amount):
            return formatLang(self.env, amount, currency_obj=self.currency_id)

        def plain(amount, precision='Product Price'):
            return formatLang(self.env, amount, dp=precision)

        for line in self._get_move_lines_to_report():
            kind = line.display_type
            if kind != 'product' and kind != 'line_note' and not (line.collapse_composition or line.collapse_prices):
                inside = kind
                rows.append({'kind': kind, 'name': line.name or '', 'amount': money(
                    line.get_section_total() if included else line.get_section_subtotal())})
                continue
            if kind == 'line_note' and not (line.collapse_composition or line.collapse_prices):
                rows.append({'kind': kind, 'name': line.name or ''})
                continue
            if line.collapse_composition or line.collapse_prices:
                for child in line._get_child_lines():
                    child_kind = child.get('display_type')
                    if child_kind in ('line_section', 'line_subsection') and not line.collapse_composition:
                        shown = child_kind == 'line_section' or not line.collapse_prices
                        rows.append({'kind': child_kind, 'name': child.get('name') or '',
                                     'amount': money(child['price_total' if included else 'price_subtotal'])
                                     if shown else ''})
                        continue
                    if child_kind == 'line_note':
                        rows.append({'kind': child_kind, 'name': child.get('name') or ''})
                        continue
                    number += 1
                    whole = line.collapse_composition
                    unit = child.get('line_uom')
                    rows.append({
                        'kind': 'product', 'number': number, 'inside': inside, 'name': child.get('name') or '',
                        'image': False,
                        'quantity': plain(1 if whole else child.get('quantity') or 0, 'Product Unit'),
                        'unit': '' if whole or not unit else unit.display_name,
                        'price': plain(child.get('price_subtotal') or 0) if whole else '',
                        'discount': '', 'tax': ', '.join(child.get('taxes') or []), 'tax_amount': '',
                        'amount': money(child['price_total' if included else 'price_subtotal']) if whole else '',
                    })
                continue
            number += 1
            code = line.product_id.default_code or ''
            name = line.name or line.product_id.display_name or ''
            if code and name.startswith('[%s]' % code):
                name = name[len(code) + 2:].strip()
            rows.append({
                'kind': 'product', 'number': number, 'inside': inside, 'name': name, 'code': code,
                'image': line.product_id.image_256,
                'quantity': plain(line.quantity, 'Product Unit'), 'unit': line.product_uom_id.name or '',
                'price': plain(line.price_unit),
                'discount': '%g%%' % round(line.discount, 2) if line.discount else '',
                'tax': ', '.join('%g%%' % tax.amount if tax.amount_type == 'percent' else tax.tax_label or tax.name
                                 for tax in line.tax_ids),
                'tax_amount': money(line.price_total - line.price_subtotal) if line.tax_ids else '',
                'amount': money(line.price_total if included else line.price_subtotal),
            })
        for index, row in enumerate(rows):
            row['alt'] = index % 2 == 1
            lines = (row.get('name') or '').split('\n')
            row['head'], row['more'] = lines[0], '\n'.join(lines[1:]).strip()
        return rows
