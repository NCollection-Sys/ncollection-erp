# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError


class ConstructionReject(models.TransientModel):
    _name = 'ncollection.construction.reject.wizard'
    _description = 'Reject a construction document'

    res_model = fields.Char(required=True)
    res_ids = fields.Char(required=True)
    note = fields.Text(string='Reason', required=True)

    def action_reject(self):
        self.ensure_one()
        Model = self.env.get(self.res_model)
        if Model is None or 'approval_step' not in Model._fields:
            raise UserError(self.env._("This document has no approval."))
        records = Model.browse([int(i) for i in self.res_ids.split(',') if i.isdigit()]).exists()
        records.check_access('read')
        records.action_reject(self.note)
        return {'type': 'ir.actions.act_window_close'}


class ConstructionPay(models.TransientModel):
    _name = 'ncollection.construction.pay.wizard'
    _description = 'Pay out, return or pay a request'

    operation = fields.Selection([('disburse', 'Pay out'), ('return', 'Return'), ('request', 'Pay a request')],
                                 required=True)
    custody_id = fields.Many2one('ncollection.construction.custody')
    request_id = fields.Many2one('ncollection.construction.payment.request')
    company_id = fields.Many2one('res.company', compute='_compute_company')
    currency_id = fields.Many2one('res.currency', compute='_compute_company')
    amount = fields.Monetary(required=True)
    date = fields.Date(default=fields.Date.context_today, required=True)
    journal_id = fields.Many2one('account.journal', required=True, check_company=True,
                                 domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', company_id)]")

    @api.depends('custody_id', 'request_id')
    def _compute_company(self):
        for wizard in self:
            document = wizard.request_id or wizard.custody_id
            wizard.company_id = document.company_id
            wizard.currency_id = document.currency_id

    def action_confirm(self):
        """The accountant's own rights make the payment: the posting is the server's."""
        self.ensure_one()
        document = self.request_id if self.operation == 'request' else self.custody_id
        if not document:
            raise UserError(self.env._("Nothing to pay."))
        document._require_group('accountant')
        document.check_access('read')
        self.journal_id.check_access('read')
        this = document.sudo()
        if self.operation == 'request':
            payment = this._pay(self.amount, self.journal_id.sudo(), self.date)
        elif self.operation == 'disburse':
            payment = this._disburse(self.journal_id.sudo(), self.date)
        else:
            payment = this._return(self.amount, self.journal_id.sudo(), self.date)
        return {'type': 'ir.actions.act_window', 'res_model': 'account.payment', 'res_id': payment.id,
                'view_mode': 'form'}


class ConstructionTemplate(models.TransientModel):
    _name = 'ncollection.construction.template.wizard'
    _description = 'Copy a BOQ template'

    boq_id = fields.Many2one('ncollection.construction.boq', required=True)
    template_id = fields.Many2one('ncollection.construction.boq', required=True, domain=[('is_template', '=', True)])

    def action_copy(self):
        self.ensure_one()
        self.boq_id._require_editable()
        self.boq_id.check_access('write')
        self.template_id.check_access('read')
        if self.boq_id.line_ids:
            raise UserError(self.env._("The BOQ already has lines."))
        # prices and rate analysis follow the template whatever the copier may see of them
        self.template_id.sudo()._copy_lines_to(self.boq_id.sudo(), keep_items=False)
        return {'type': 'ir.actions.act_window_close'}


class ConstructionControls(models.TransientModel):
    """The two control settings of the active company. A Construction Administrator does not hold the right to edit
    companies, and does not need it for these."""
    _name = 'ncollection.construction.controls'
    _description = 'Construction controls'

    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, readonly=True, required=True)
    segregation = fields.Boolean(string='Separate construction duties',
                                 default=lambda self: self.env.company.nc_construction_segregation,
                                 help="Whoever submits a document "
                                      "cannot approve it, and nobody signs two of its steps.")
    overrun = fields.Float(string='Accepted quantity overrun %',
                           default=lambda self: self.env.company.nc_construction_overrun,
                           help="How far measured work may exceed the approved quantity "
                                "before a variation is required.")

    one_open = fields.Boolean(
        string='One open document per contract', default=lambda self: self.env.company.nc_construction_one_open,
        help="A contract has one measurement and one progress certificate in preparation or in review at a time.")
    invoice_progress = fields.Boolean(
        string='Progress on the invoice', default=lambda self: self.env.company.nc_construction_invoice_progress,
        help="Each invoice line says how much of the item it certifies, how much is certified to date, and the last "
             "invoice of the item.")

    def action_save(self):
        self.ensure_one()
        if not self.env.user.has_group('ncollection_construction.group_admin'):
            raise AccessError(self.env._("Your Construction role does not allow this."))
        if not 0 <= self.overrun <= 100:
            raise UserError(self.env._("The overrun is between 0 and 100%."))
        self.env.company.sudo().write({'nc_construction_segregation': self.segregation,
                                       'nc_construction_overrun': self.overrun,
                                       'nc_construction_one_open': self.one_open,
                                       'nc_construction_invoice_progress': self.invoice_progress})
        return {'type': 'ir.actions.act_window_close'}


class ConstructionReportPrint(models.TransientModel):
    """What a report is printed from: the filters, never the figures. The figures are read again as the user."""
    _name = 'ncollection.construction.report.print'
    _description = 'Construction report printout'

    kind = fields.Char(required=True)
    filters = fields.Json()
