# -*- coding: utf-8 -*-
"""What was done on site, and how much of it was accepted. Written by the site, accepted by somebody else.

A measurement is NOT a certificate: 50 executed and 40 accepted leaves 10 in review and out of every certificate.
Work a subcontractor did on an owner item is measured ONCE, on the owner item, naming the subcontract; both
certificates then draw on that one measurement."""
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .contract import qty_gt


class ConstructionMeasurement(models.Model):
    _name = 'ncollection.construction.measurement'
    _inherit = ['ncollection.construction.workflow', 'ncollection.construction.printable',
                'nc.document.print.mixin', 'nc.attachment.mixin']
    _description = 'Site measurement'
    _order = 'date desc, id desc'

    name = fields.Char(string='Number', readonly=True, copy=False, default='/')
    contract_id = fields.Many2one('ncollection.construction.contract', required=True, index=True, ondelete='restrict',
                                  domain=[('state', '=', 'approved')])
    project_id = fields.Many2one(related='contract_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='contract_id.company_id', store=True)
    subcontract_id = fields.Many2one(
        'ncollection.construction.contract', string='Done by subcontract', index=True, ondelete='restrict',
        domain="[('project_id', '=', project_id), ('direction', '=', 'subcontract'), ('state', '=', 'approved')]")
    date = fields.Date(required=True, default=fields.Date.context_today)
    engineer_id = fields.Many2one('res.users', string='Measured by', default=lambda self: self.env.user, required=True)
    location = fields.Char(string='Place on site')
    note = fields.Text()
    line_ids = fields.One2many('ncollection.construction.measurement.line', 'measurement_id', copy=True)
    reversal_of_id = fields.Many2one('ncollection.construction.measurement', string='Corrects', readonly=True,
                                     copy=False)
    is_opening = fields.Boolean(string='Opening quantities', readonly=True, copy=False)

    # the reviewer sets the accepted quantity while the document is in review
    _nc_report = 'ncollection_construction.report_measurement'

    @api.model_create_multi
    def create(self, vals_list):
        documents = super().create(vals_list)
        for document in documents:
            document.sudo().name = self.env['ir.sequence'].with_company(document.company_id).next_by_code(
                'ncollection.construction.measurement') or '/'
        return documents

    @api.constrains('contract_id', 'subcontract_id')
    def _check_subcontract(self):
        for doc in self.filtered('subcontract_id'):
            sub = doc.subcontract_id
            if doc.contract_id.direction != 'owner' or sub.direction != 'subcontract' \
                    or sub.project_id != doc.project_id:
                raise ValidationError(self.env._("Name a subcontract of the same project on an owner measurement."))

    def _check_ready(self):
        if not self.line_ids:
            raise UserError(self.env._("Add the measured items."))
        if self.contract_id.state != 'approved':
            raise UserError(self.env._("The contract is not in force."))

    def action_submit(self):
        result = super().action_submit()
        for line in self.sudo().line_ids:
            line.accepted_qty = line.quantity       # a proposal; the reviewer may accept less
        return result

    def _before_approved(self):
        contracts = self.contract_id | self.subcontract_id
        contracts._construction_lock()
        limit = 1 + self.company_id.nc_construction_overrun / 100.0
        for line in self.line_ids:
            item = line.item_id
            if line.accepted_qty and not self.reversal_of_id and self.project_id.nc_require_inspection \
                    and not self.is_opening:
                self.env['ncollection.construction.inspection']._require_passed(item)
            after = item.accepted_qty + line.accepted_qty
            if qty_gt(item.uom_id, after, item.planned_qty * limit):
                raise UserError(self.env._(
                    "%(item)s: %(done)s would be accepted of %(planned)s. More work needs an approved variation.",
                    item=item.display_name, done=after, planned=item.planned_qty))
            if self.subcontract_id:
                share = item.share_item_ids.filtered(lambda s, sub=self.subcontract_id: s.contract_id == sub)
                if not share:
                    raise UserError(self.env._("%s is not in that subcontract.", item.display_name))
                done = share.accepted_qty + item.uom_id._compute_quantity(line.accepted_qty, share.uom_id, round=False)
                if qty_gt(share.uom_id, done, share.planned_qty * limit):
                    raise UserError(self.env._("%s: more than the subcontractor's share.", item.display_name))
                if qty_gt(share.uom_id, share.certified_qty, done):
                    raise UserError(self.env._("%s: this work was already certified.", item.display_name))
            if qty_gt(item.uom_id, item.certified_qty, after) or qty_gt(item.uom_id, 0.0, after):
                raise UserError(self.env._("%s: this work was already certified.", item.display_name))

    def action_approve(self):
        waiting = self.env['ncollection.construction.certificate'].sudo().search(
            [('opening_measurement_id', 'in', self.ids), ('state', '!=', 'cancelled')], limit=1)
        if waiting:
            raise UserError(self.env._("These quantities are accepted together with %s: approve that one.",
                                       waiting.name))
        return super().action_approve()

    def _before_cancel(self):
        if self.state == 'approved':
            raise UserError(self.env._("Accepted work is corrected with a reversal."))

    def action_reverse(self):
        """A linked correction with the opposite quantities. It is reviewed like any measurement."""
        self.ensure_one()
        self.check_access('write')
        if self.state != 'approved' or self.reversal_of_id:
            raise UserError(self.env._("Only an accepted measurement can be reversed."))
        if self.search_count([('reversal_of_id', '=', self.id), ('state', '!=', 'cancelled')], limit=1):
            raise UserError(self.env._("A reversal already exists."))
        new = self.copy({'note': self.env._("Reversal of %s", self.name)})
        new.sudo().write({'reversal_of_id': self.id})
        for line, source in zip(new.sudo().line_ids, self.sudo().line_ids):
            line.write({'quantity': -source.accepted_qty, 'percent': 0.0})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id, 'view_mode': 'form'}

    def _nc_print_kind_label(self):
        return self.env._('Site measurement')


class ConstructionMeasurementLine(models.Model):
    _name = 'ncollection.construction.measurement.line'
    _inherit = 'ncollection.construction.line'
    _description = 'Measured item'
    _document_field = 'measurement_id'

    measurement_id = fields.Many2one('ncollection.construction.measurement', required=True, index=True,
                                     ondelete='cascade')
    contract_id = fields.Many2one(related='measurement_id.contract_id', store=True, index=True)
    subcontract_id = fields.Many2one(related='measurement_id.subcontract_id', store=True, index=True)
    project_id = fields.Many2one(related='measurement_id.project_id', store=True, index=True)
    company_id = fields.Many2one(related='measurement_id.company_id', store=True)
    date = fields.Date(related='measurement_id.date', store=True)
    item_id = fields.Many2one('ncollection.construction.boq.item', string='Work item', required=True, index=True,
                              ondelete='restrict', domain="[('contract_id', '=', contract_id)]")
    uom_id = fields.Many2one(related='item_id.uom_id')
    task_id = fields.Many2one('project.task', string='Activity', domain="[('project_id', '=', project_id)]")
    percent = fields.Float(string='% of the item', help="Fills the quantity from the item's contract quantity.")
    quantity = fields.Float(string='Executed', digits='Product Unit', compute='_compute_quantity', store=True,
                            readonly=False)
    accepted_qty = fields.Float(string='Accepted', digits='Product Unit', copy=False)
    note = fields.Char()

    @api.depends('percent')
    def _compute_quantity(self):
        for line in self:
            if line.percent:
                line.quantity = line.item_id.planned_qty * line.percent / 100.0

    def write(self, vals):
        # the one thing the REVIEWER writes on a submitted measurement
        if set(vals) <= {'accepted_qty', 'note'} and not self.env.su:
            documents = self.measurement_id
            if all(d.state == 'submitted' for d in documents):
                for doc in documents:
                    doc._require_own_content()
                    steps = doc._approval_steps()
                    doc._check_may_approve(steps[doc.approval_step:doc.approval_step + 1])
                return super(ConstructionMeasurementLine, self.sudo()).write(vals)
        return super().write(vals)

    @api.constrains('item_id', 'measurement_id', 'quantity', 'accepted_qty')
    def _check_line(self):
        for line in self:
            if line.item_id.contract_id != line.measurement_id.contract_id:
                raise ValidationError(self.env._("The work item belongs to another contract."))
            if line.quantity < 0 and not line.measurement_id.reversal_of_id:
                raise ValidationError(self.env._("A measured quantity cannot be negative."))
            if abs(line.accepted_qty) > abs(line.quantity) + 1e-6:
                raise ValidationError(self.env._("More was accepted than was executed."))
