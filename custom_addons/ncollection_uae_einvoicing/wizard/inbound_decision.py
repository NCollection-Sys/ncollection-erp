# -*- coding: utf-8 -*-
"""Two received e-invoices claim one number or one UUID: a manager says what the supplier answered."""

from odoo import fields, models


class EInvoiceInboundDecision(models.TransientModel):
    _name = 'ncollection.einvoice.inbound.decision'
    _description = 'Decide about a received e-invoice with a conflicting identity'

    inbound_id = fields.Many2one('ncollection.einvoice.inbound', required=True, readonly=True, ondelete='cascade')
    decision = fields.Selection(
        [('different', 'It is another document: check it and prepare its draft bill'),
         ('reject', 'It is not valid: keep it on record only')], string='Decision')
    reason = fields.Char(string='What the supplier said')

    def action_decide(self):
        self.ensure_one()
        self.inbound_id._nc_decide(self.decision, self.reason)
        return {'type': 'ir.actions.act_window_close'}
