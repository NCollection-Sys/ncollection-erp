# -*- coding: utf-8 -*-
"""The explicit confirmation that a company's REAL e-invoices may leave through its provider."""

from odoo import api, fields, models
from odoo.exceptions import UserError


class EInvoiceLiveWizard(models.TransientModel):
    _name = 'ncollection.einvoice.live.wizard'
    _description = 'Confirm real UAE e-invoices for a company'

    provider_id = fields.Many2one('ncollection.einvoice.provider', required=True, readonly=True, ondelete='cascade')
    company_id = fields.Many2one(related='provider_id.company_id')
    company_tin = fields.Char(string='TIN', related='provider_id.company_id.partner_id.nc_tin')
    company_trn = fields.Char(string='TRN', related='provider_id.company_id.partner_id.nc_trn')
    problems = fields.Text(string='Still missing', compute='_compute_problems')
    typed_tin = fields.Char(string="Type the company's TIN")
    understood = fields.Boolean(string='From now on e-invoices of this company are real tax documents')

    @api.depends('provider_id')
    def _compute_problems(self):
        for wizard in self:
            wizard.problems = '\n'.join(wizard.provider_id._nc_live_problems()) if wizard.provider_id else False

    def action_confirm(self):
        self.ensure_one()
        self.provider_id._nc_require_operator()
        if not self.understood or (self.typed_tin or '').strip() != (self.company_tin or ''):
            raise UserError(self.env._("Tick the statement and type the TIN of this company."))
        self.provider_id._nc_live_confirm()
        return {'type': 'ir.actions.act_window_close'}
