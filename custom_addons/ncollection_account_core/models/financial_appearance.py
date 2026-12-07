# -*- coding: utf-8 -*-
"""Financial Appearance: how financial tables LOOK, per company (extends Request 09.2's Financial Colours).

ONE record per company (``ncollection.fin.appearance``), read by every user of that company, changed only by an
Accounting Manager or the Workspace Administrator (ACL + record rule). It decides presentation only:
  * debit / credit amount colours, incoming / outgoing colours, transaction-type colours, status-badge colours,
    optional row tint by direction;
  * how a ZERO amount is shown in the web client: ``0.00`` or ``—``.
Nothing here changes a stored value, a total, a running balance, a conversion, an export or an API answer: the web
client receives these preferences in its session and applies CSS custom properties and one display rule.

Colours are 6-digit hex only (no CSS can be injected) and must keep a contrast of at least 4.5:1 against white
(text) or under white text (badges). With "Custom colours" off, the company palette (Financial Colours) applies
alone, exactly as before.
"""
import re

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.http import request

HEX = re.compile(r'#[0-9a-fA-F]{6}')
DEFAULTS = {
    'debit_color': '#1f4e8c', 'credit_color': '#8a4b0f', 'in_color': '#1f5fae', 'out_color': '#b3261e',
    'type_in_color': '#1e6b45', 'type_out_color': '#9a3412', 'status_done_color': '#1e6b45',
    'status_progress_color': '#1f5fae', 'status_pending_color': '#8a5f10', 'status_cancel_color': '#6b7280',
    # R06 (release twelve): the three business transaction types of the bank / cash journal Transactions
    'txn_payment_color': '#9a3412', 'txn_receipt_color': '#1e6b45', 'txn_transfer_color': '#1f5fae',
}
TXN_FIELDS = ('txn_payment_color', 'txn_receipt_color', 'txn_transfer_color')
COLOR_FIELDS = tuple(DEFAULTS)


def _luminance(hex_color):
    def channel(c):
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_with_white(hex_color):
    return 1.05 / (_luminance(hex_color) + 0.05)


class NcFinAppearance(models.Model):
    _name = 'ncollection.fin.appearance'
    _description = 'Financial Appearance'

    company_id = fields.Many2one('res.company', required=True, ondelete='cascade', index=True,
                                 default=lambda self: self.env.company)
    use_custom = fields.Boolean('Custom colours', help="Off: the company's Financial Colours palette applies alone.")
    debit_color = fields.Char('Debit amounts', default=DEFAULTS['debit_color'])
    credit_color = fields.Char('Credit amounts', default=DEFAULTS['credit_color'])
    in_color = fields.Char('Incoming', default=DEFAULTS['in_color'])
    out_color = fields.Char('Outgoing', default=DEFAULTS['out_color'])
    type_in_color = fields.Char('Transaction type: incoming', default=DEFAULTS['type_in_color'])
    type_out_color = fields.Char('Transaction type: outgoing', default=DEFAULTS['type_out_color'])
    status_done_color = fields.Char('Status: done / paid', default=DEFAULTS['status_done_color'])
    status_progress_color = fields.Char('Status: in progress', default=DEFAULTS['status_progress_color'])
    status_pending_color = fields.Char('Status: waiting', default=DEFAULTS['status_pending_color'])
    status_cancel_color = fields.Char('Status: cancelled', default=DEFAULTS['status_cancel_color'])
    txn_payment_color = fields.Char('Payment colour', default=DEFAULTS['txn_payment_color'])
    txn_receipt_color = fields.Char('Receipt colour', default=DEFAULTS['txn_receipt_color'])
    txn_transfer_color = fields.Char('Internal Transfer colour', default=DEFAULTS['txn_transfer_color'])
    row_tint = fields.Boolean('Tint rows by direction',
                              help="A light background on incoming / outgoing rows, in their colour.")
    zero_display = fields.Selection([('number', '0.00'), ('dash', '—')], string='Show zero amounts as',
                                    default='number', required=True,
                                    help="Display only: a zero stays zero in totals, balances, exports and the API.")

    coa_display_mode = fields.Selection(
        [('classic', 'Classic List View'), ('tree', 'Hierarchical Tree View')],
        string='Chart of Accounts Display Mode',
        default='classic', required=True,
        help="How Accounting > Configuration > Chart of Accounts opens for this company. Classic: Odoo's table "
             "(the default). Hierarchical: the accounts under their categories and real account groups, with codes. "
             "Display only: no account, balance or journal item changes.")

    _company_unique = models.Constraint('UNIQUE(company_id)', 'A company has one financial appearance.')

    @api.constrains(*COLOR_FIELDS)
    def _check_colors(self):
        for record in self:
            for name in COLOR_FIELDS:
                value = record[name]
                if not value or not HEX.fullmatch(value):
                    raise ValidationError(self.env._("%(field)s must be a colour like #1f5fae.",
                                                     field=record._fields[name].string))
                if contrast_with_white(value) < 4.5:
                    raise ValidationError(self.env._(
                        "%(field)s is too light to read (contrast %(ratio).1f:1, at least 4.5:1 is needed).",
                        field=record._fields[name].string, ratio=contrast_with_white(value)))

    @api.model
    def _nc_for_company(self, company=None):
        company = company or self.env.company
        record = self.sudo().search([('company_id', '=', company.id)], limit=1)
        return record or self.sudo().create({'company_id': company.id})

    @api.model
    def nc_coa_mode(self):
        """The Chart of Accounts display mode of the CURRENT company (read live, so a change applies on the next
        opening without reloading the browser). Classic when nothing was chosen."""
        record = self.sudo().search([('company_id', '=', self.env.company.id)], limit=1)
        return record.coa_display_mode if record else 'classic'

    def action_reset_defaults(self):
        self.write(dict(DEFAULTS, row_tint=False, zero_display='number'))
        return True

    @api.model
    def nc_action_open(self):
        """Settings > Accounting > Financial Appearance: the CURRENT company's record (as the user)."""
        # the user's right first: a reader who may not edit never makes the record exist
        self.check_access('write')
        record = self._nc_for_company()
        record.with_env(self.env).check_access('write')
        return {'type': 'ir.actions.act_window', 'name': self.env._("Financial Appearance"), 'res_model': self._name,
                'res_id': record.id, 'view_mode': 'form', 'target': 'current'}

    def _nc_session_value(self):
        self.ensure_one()
        value = {'custom': self.use_custom, 'zero': self.zero_display, 'tint': self.row_tint,
                 'coa': self.coa_display_mode}
        if self.use_custom:
            value.update({name: self[name] for name in COLOR_FIELDS})
        # transaction-type colours apply with or without "Custom colours" (they have no palette equivalent)
        value['txn'] = {name: self[name] or DEFAULTS[name] for name in TXN_FIELDS}
        return value


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        info = super().session_info()
        if request and request.session.uid:
            appearance = self.env['ncollection.fin.appearance'].sudo().search(
                [('company_id', '=', self.env.company.id)], limit=1)
            info['nc_fin_appearance'] = appearance._nc_session_value() if appearance else \
                {'custom': False, 'zero': 'number', 'tint': False, 'coa': 'classic',
                 'txn': {name: DEFAULTS[name] for name in TXN_FIELDS}}
        return info
