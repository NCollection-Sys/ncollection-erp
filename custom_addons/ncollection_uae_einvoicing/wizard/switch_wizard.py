# -*- coding: utf-8 -*-
"""The change of service provider, seen before it happens, and the settling of an open outcome by written evidence."""

from odoo import api, fields, models
from odoo.exceptions import UserError


class EInvoiceSwitchWizard(models.TransientModel):
    _name = 'ncollection.einvoice.switch.wizard'
    _description = 'Change the UAE e-invoicing service provider of a company'

    candidate_id = fields.Many2one('ncollection.einvoice.provider', string='New connection', required=True,
                                   readonly=True, ondelete='cascade')
    company_id = fields.Many2one(related='candidate_id.company_id')
    company_tin = fields.Char(string='TIN', related='candidate_id.company_id.partner_id.nc_tin')
    candidate_environment = fields.Char(string='Environment', compute='_compute_preview')
    current_id = fields.Many2one('ncollection.einvoice.provider', string='In use now', compute='_compute_preview')
    current_state = fields.Selection(related='current_id.nc_link_state', string='Its status')
    pending_count = fields.Integer(string='Still to be sent', compute='_compute_preview')
    unknown_count = fields.Integer(string='Outcome unknown', compute='_compute_preview')
    followed_count = fields.Integer(string='Sent, answer still open', compute='_compute_preview')
    blockers = fields.Text(string='Before the change', compute='_compute_preview')
    ends_reception = fields.Boolean(compute='_compute_preview')
    typed_tin = fields.Char(string="Type the company's TIN")

    @api.depends('candidate_id')
    def _compute_preview(self):
        for wizard in self:
            candidate = wizard.candidate_id
            current = candidate and candidate._nc_current().with_env(self.env)
            wizard.current_id = current if current != candidate else False
            wizard.candidate_environment = candidate and candidate._nc_environment()
            wizard.ends_reception = bool(candidate) and 'inbound' not in candidate._nc_capabilities()
            figures = wizard.current_id._nc_outstanding() if wizard.current_id else (0, 0, 0)
            wizard.pending_count, wizard.unknown_count, wizard.followed_count = figures
            wizard.blockers = '\n'.join(
                (candidate._nc_approval_problems() if candidate else [])
                + (wizard.current_id._nc_drain_problems() if wizard.current_id else [])) or False

    def _nc_reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.env._("Change of service provider")}

    def action_drain(self):
        self.ensure_one()
        self.current_id.action_nc_drain()
        return self._nc_reopen()

    def action_resume(self):
        self.ensure_one()
        self.current_id.action_nc_resume()
        return {'type': 'ir.actions.act_window_close'}

    def action_switch(self):
        self.ensure_one()
        self.candidate_id._nc_require_operator()
        if (self.typed_tin or '').strip() != (self.company_tin or ''):
            raise UserError(self.env._("Type the TIN of this company to confirm the change."))
        self.candidate_id.action_nc_activate()
        return {'type': 'ir.actions.act_window_close'}


class EInvoiceSettleWizard(models.TransientModel):
    _name = 'ncollection.einvoice.settle.wizard'
    _description = 'Settle an unknown e-invoice outcome by written evidence'

    submission_id = fields.Many2one('ncollection.einvoice.submission', required=True, readonly=True,
                                    ondelete='cascade')
    provider_id = fields.Many2one(related='submission_id.provider_id')
    outcome = fields.Selection(
        [('held', 'The provider holds the document'), ('absent', 'The provider never received the document'),
         ('refused', 'The document was refused or never delivered')],
        string='What the provider stated in writing')
    is_taken = fields.Boolean(compute='_compute_is_taken')
    document_id = fields.Char(string="The provider's document ID")
    reference = fields.Char(string='Reference of the statement')
    attachment_ids = fields.Many2many('ir.attachment', string='The statement')

    @api.depends('submission_id')
    def _compute_is_taken(self):
        for wizard in self:
            wizard.is_taken = wizard.submission_id.state == 'done'

    def action_settle(self):
        self.ensure_one()
        if not self.outcome:
            raise UserError(self.env._("Choose what the provider stated."))
        self.submission_id._nc_settle(self.outcome, self.document_id, self.reference, self.attachment_ids)
        return {'type': 'ir.actions.act_window_close'}
