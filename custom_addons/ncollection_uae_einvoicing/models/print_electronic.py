# -*- coding: utf-8 -*-
"""The printed copy of an e-invoice: every figure and name comes from the prepared document that became the XML, so the
paper can never say something else. An invoice prints this way only while it has an officially validated e-invoice
nobody refused; until then, and when the company chose so, it prints as its regular invoice."""

import base64

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import format_date, format_datetime, formatLang

TEMPLATE = 'ncollection_uae_einvoicing.report_einvoice_document'


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _get_name_invoice_report(self):
        self.ensure_one()
        if self._nc_printable_einvoice():
            return TEMPLATE
        return super()._get_name_invoice_report()

    def _nc_printable_einvoice(self):
        self.ensure_one()
        none = self.env['ncollection.einvoice'].sudo()
        if self.state != 'posted' or not none.env['ncollection.einvoice.config'].search_count(
                [('company_id', '=', self.company_id.id), ('enabled', '=', True),
                 ('print_template', '=', 'electronic')], limit=1):
            return none
        record = none.search([('move_id', '=', self.id)], order='revision desc', limit=1)
        if record.local_state != 'validated' or not record.payload_json or record._nc_is_refused():
            return none
        if not record.locked:
            try:
                record._nc_require_unchanged()
            except UserError:       # the books moved on: this is no copy of the invoice any more
                return none
        return record

    def _nc_electronic_print(self):
        """Everything the template shows, formatted for the document's language."""
        self.ensure_one()
        env, record = self.env, self._nc_printable_einvoice()
        payload, figures = record.payload(), record.payload()['figures']
        config = env['ncollection.einvoice.config'].sudo().search([('company_id', '=', self.company_id.id)], limit=1)
        submission = record.current_submission_id
        currency = payload['currency']

        def number(value, digits=2):
            return formatLang(env, float(value or 0), digits=digits)

        def plain(value):       # a quantity or a price as entered, at least two decimals
            decimals = len(str(value or '').partition('.')[2].rstrip('0'))
            return number(value, min(max(decimals, 2), 6))

        def day(value):
            return format_date(env, value) if value else ''

        kinds = {'S': env._("Standard rate"), 'Z': env._("Zero rated"), 'E': env._("Exempt"),
                 'AE': env._("Reverse charge"), 'O': env._("Not subject to VAT"), 'N': env._("Margin scheme")}
        flags = {'free_zone': env._("Free zone"), 'deemed_supply': env._("Deemed supply"),
                 'margin_scheme': env._("Margin scheme"), 'summary': env._("Summary invoice"),
                 'continuous_supply': env._("Continuous supply"), 'agent_billing': env._("Agent billing"),
                 'ecommerce': env._("E-commerce"), 'export': env._("Export")}
        credit = payload['kind'] == 'credit_note'

        def rate(value):
            return '%g%%' % float(value) if value not in (None, '') else ''

        def party(data):
            emirate_or_state = data.get('subdivision')
            address = [data.get('street'), data.get('street2'), data.get('city'), emirate_or_state, data.get('postal'),
                       data.get('country')]
            registry = ' '.join(x for x in (data.get('legal_type'), data.get('legal_id')) if x)
            return {'name': data.get('name') or '', 'trn': data.get('trn') or '',
                    'endpoint': ':'.join(x for x in (data.get('endpoint_scheme'), data.get('endpoint_id')) if x),
                    'registry': registry, 'authority': data.get('legal_authority') or '',
                    'address': ', '.join(x for x in address if x)}

        payment = payload.get('payment') or {}
        lines = [{
            'id': line['id'], 'name': line['name'], 'code': line.get('seller_item_id') or '',
            'quantity': plain(line['qty']), 'unit': line['unit_code'], 'price': plain(line['price_net']),
            'net': number(line['net']), 'vat': ' · '.join(x for x in (line['category'], rate(line['rate'])) if x),
            'tax': number(line['odoo_tax']), 'reason': line.get('reason') or '',
        } for line in payload['lines']]
        total = float(figures['tax_inclusive'])
        paid = self.amount_total - self.amount_residual
        return {
            'record': record, 'lines': lines, 'seller': party(payload['seller']), 'buyer': party(payload['buyer']),
            'credit': credit, 'number': payload['number'], 'issue_date': day(payload['issue_date']),
            'supply_date': day(payload['vat_point_date'] or payload['issue_date']),
            'due_date': day(payload['due_date']),
            'type': payload['type_code'], 'transaction': payload['transaction_type_code'],
            'transaction_name': ', '.join(label for key, label in flags.items() if payload['flags'].get(key))
            or env._("Standard supply"),
            'currency': currency, 'reference': self.ref or self.invoice_origin or '',
            'preceding': ', '.join(p.get('number') or p.get('id') or '' for p in payload.get('preceding') or []),
            'note': payload.get('note') or '',
            'breakdown': [{'category': row['category'], 'name': kinds.get(row['category'], ''),
                           'rate': rate(row['rate']), 'taxable': number(row['taxable']), 'tax': number(row['tax'])}
                          for row in figures['breakdown']],
            'means': payment.get('means_code') or '',
            'means_name': config._nc_means_name(payment.get('means_code')), 'account': payment.get('account_id') or '',
            'net_sum': number(figures['line_extension']),
            'allowances': number(figures['allowance_total']) if figures.get('allowance_total') else '',
            'charges': number(figures['charge_total']) if figures.get('charge_total') else '',
            'without_vat': number(figures['tax_exclusive']), 'vat': number(figures['tax_total']),
            'vat_aed': formatLang(env, abs(self.amount_tax_signed), digits=2)
            if currency != 'AED' and self.company_currency_id.name == 'AED' else '',
            'rate': payload.get('exchange_rate') or '',
            'with_vat': number(total), 'paid': number(paid), 'due': number(self.amount_residual),
            'sent': record.submission_state in ('submitted', 'asp_accepted'), 'test': record.is_test_environment,
            'reported': record.fta_state == 'reported',
            'provider': submission.provider_id.name or '', 'message_id': record.asp_reference or '',
            'sent_at': format_datetime(env, submission.last_attempt_at, tz='Asia/Dubai', dt_format='short')
            if submission.last_attempt_at else '',
            'profile': record.customization_id or '', 'uuid': payload['uuid'],
            'qr': self._nc_check_code(payload) if config.print_check_code else '',
        }

    def _nc_check_code(self, payload):
        """The invoice's own facts, readable by any scanner. No address of a provider: none publishes one."""
        text = '\n'.join((
            'Seller TRN: %s' % (payload['seller'].get('trn') or ''), 'Invoice: %s' % payload['number'],
            'Date: %s' % payload['issue_date'],
            'Total: %s %s' % (payload['currency'], payload['figures']['tax_inclusive']), 'ID: %s' % payload['uuid']))
        image = self.env['ir.actions.report'].barcode('QR', text, width=220, height=220, barBorder=0)
        return 'data:image/png;base64,%s' % base64.b64encode(image).decode()
