# -*- coding: utf-8 -*-
"""Customers who asked to stop, per WhatsApp number. Nothing of ours is sent to them until they write "start"."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .phone import wa_number


class WhatsappBlocklist(models.Model):
    _name = 'ncollection.whatsapp.blocklist'
    _description = 'WhatsApp Blocklist'
    _order = 'id desc'
    _rec_name = 'number'

    number = fields.Char(string='Phone Number', required=True, index=True,
                         help="International format, for example +971501234567.")
    account_id = fields.Many2one('ncollection.whatsapp.account', required=True, ondelete='cascade', index=True,
                                 default=lambda self: self.env['ncollection.whatsapp.account'].search([], limit=1))
    company_ids = fields.Many2many(related='account_id.company_ids')
    active = fields.Boolean(default=True, help="Off: the customer may be written to again.")
    reason = fields.Selection([('customer', 'Asked by the customer'), ('manual', 'Added by hand')], default='manual',
                              required=True, readonly=True)

    _number_unique = models.Constraint('UNIQUE(account_id, number)', "This number is already in the list.")

    @api.model
    def _nc_clean(self, vals):
        if vals.get('number'):
            number = wa_number(self.env, vals['number'])
            if not number:
                raise ValidationError(self.env._("%s is not a phone number in the international format.",
                                                 vals['number']))
            vals = {**vals, 'number': number}
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._nc_clean(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._nc_clean(vals))

    @api.model
    def _nc_set(self, account, number, blocked):
        row = self.sudo().with_context(active_test=False).search(
            [('account_id', '=', account.id), ('number', '=', number)], limit=1)
        if row:
            row.active = blocked
        elif blocked:
            self.sudo().create({'account_id': account.id, 'number': number, 'reason': 'customer'})

    @api.model
    def _nc_blocked(self, account, numbers):
        return set(self.sudo().search([
            ('account_id', '=', account.id), ('number', 'in', list(numbers))]).mapped('number'))
