# -*- coding: utf-8 -*-
"""What was done on site, and how much of it was accepted. Written by the site, accepted by somebody else.

A measurement is NOT a certificate: 50 executed and 40 accepted leaves 10 in review and out of every certificate.
The sheet shows, per item, what was accepted before, this period and the total to date, in quantity and in percent.
A correction takes part of an accepted quantity back: negative, flagged, with its reason, and reviewed like the rest.
Work a subcontractor did on an owner item is measured ONCE, on the owner item, naming the subcontract; both
certificates then draw on that one measurement."""
from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .contract import qty_gt, qty_zero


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
    currency_id = fields.Many2one(related='contract_id.currency_id')
    date_from = fields.Date(string='Period from')
    date = fields.Date(string='Period to', required=True, default=fields.Date.context_today)
    engineer_id = fields.Many2one('res.users', string='Measured by', default=lambda self: self.env.user, required=True)
    location = fields.Char(string='Place on site')
    note = fields.Text()
    line_ids = fields.One2many('ncollection.construction.measurement.line', 'measurement_id', copy=True)
    reversal_of_id = fields.Many2one('ncollection.construction.measurement', string='Corrects', readonly=True,
                                     copy=False)
    is_opening = fields.Boolean(string='Opening quantities', readonly=True, copy=False)
    is_correction = fields.Boolean(string='Correction', help="Its quantities may be negative: part of what was "
                                                             "accepted before is taken back.")
    from_portal = fields.Boolean(string='Sent from the portal', readonly=True, copy=False)

    # what the sheet is worth, at the prices in force on its date
    contract_amount = fields.Monetary(string='Contract value', compute='_compute_value', compute_sudo=True,
                                      groups='ncollection_construction.group_price')
    before_amount = fields.Monetary(string='Accepted before', compute='_compute_value', compute_sudo=True,
                                    groups='ncollection_construction.group_price')
    amount_total = fields.Monetary(string='This period', compute='_compute_value', compute_sudo=True,
                                   groups='ncollection_construction.group_price')
    cumulative_amount = fields.Monetary(string='Total to date', compute='_compute_value', compute_sudo=True,
                                        groups='ncollection_construction.group_price')

    # the reviewer sets the accepted quantity while the document is in review
    _nc_report = 'ncollection_construction.report_measurement'

    @api.model_create_multi
    def create(self, vals_list):
        documents = super().create(vals_list)
        for document in documents:
            document.sudo().name = self.env['ir.sequence'].with_company(document.company_id).next_by_code(
                'ncollection.construction.measurement') or '/'
        return documents

    @api.depends('line_ids.amount', 'line_ids.before_qty', 'line_ids.contract_qty', 'line_ids.unit_price')
    def _compute_value(self):
        for doc in self:
            lines, money = doc.line_ids, doc.currency_id or self.env.company.currency_id
            doc.contract_amount = sum(money.round(x.contract_qty * x.unit_price) for x in lines)
            doc.before_amount = sum(money.round(x.before_qty * x.unit_price) for x in lines)
            doc.amount_total = sum(lines.mapped('amount'))
            doc.cumulative_amount = doc.before_amount + doc.amount_total

    @api.constrains('contract_id', 'subcontract_id')
    def _check_one_open(self):
        """An option of the company. The balances do not depend on it: they are protected by locks."""
        for doc in self.sudo().filtered(lambda d: d.company_id.nc_construction_one_open and not d.is_opening
                                        and not d.reversal_of_id):
            other = self.sudo().search([
                ('contract_id', '=', doc.contract_id.id), ('subcontract_id', '=', doc.subcontract_id.id),
                ('state', 'in', ('draft', 'submitted', 'rejected')), ('reversal_of_id', '=', False),
                ('is_opening', '=', False), ('id', '!=', doc.id)], limit=1)
            if other:
                raise ValidationError(self.env._("Finish %s first: a contract has one open measurement at a time.",
                                                 other.name))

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
        if self.is_correction and not (self.note or '').strip():
            raise UserError(self.env._("Write in the notes what the correction is for."))
        self.contract_id._require_open()

    def _sheet_items(self):
        """The items of the BOQ in force, in its order; for a subcontractor's work, the items he has a share of."""
        items = self.contract_id.boq_id.line_ids.filtered(lambda x: x.kind == 'item').item_id
        if self.subcontract_id:
            items &= self.sudo().subcontract_id.item_ids.source_item_id.with_env(self.env)
        return items

    def action_load_items(self):
        """Every BOQ item that is not on the sheet yet, with what was accepted before; the site fills this period.
        Items left empty go away when the sheet is sent."""
        for doc in self:
            doc._require_editable()
            doc._require_own_content()
            limit = 1 + doc.company_id.nc_construction_overrun / 100.0
            items = (doc._sheet_items() - doc.line_ids.item_id).filtered(
                lambda i, doc=doc, limit=limit: doc.is_correction and not qty_zero(i.uom_id, i.accepted_qty)
                or not doc.is_correction and qty_gt(i.uom_id, i.planned_qty * limit, i.accepted_qty))
            doc.line_ids = [Command.create({'item_id': item.id}) for item in items]

    def action_create_certificate(self):
        """The certificate in preparation for this contract, or a new one, with everything accepted so far."""
        self.ensure_one()
        self.check_access('read')
        Certificate = self.env['ncollection.construction.certificate']
        found = Certificate.search([
            ('contract_id', '=', self.contract_id.id), ('kind', '=', 'progress'), ('reversal_of_id', '=', False),
            ('is_opening', '=', False), ('state', 'in', ('draft', 'rejected'))], limit=1, order='id desc')
        if not found:
            found = Certificate.create({'contract_id': self.contract_id.id, 'date_from': self.date_from,
                                        'date': max(self.date, fields.Date.context_today(self))})
        found.action_load_available()
        if not found.line_ids:
            raise UserError(self.env._("Everything accepted on this contract is already certified."))
        return {'type': 'ir.actions.act_window', 'res_model': found._name, 'res_id': found.id, 'view_mode': 'form'}

    def action_submit(self):
        for doc in self:
            doc.check_access('write')
            if doc.state in ('draft', 'rejected') and not doc.reversal_of_id:
                doc.line_ids.filtered(lambda x: qty_zero(x.uom_id, x.quantity)).unlink()
        result = super().action_submit()
        for line in self.sudo().line_ids:
            line.accepted_qty = line.quantity       # a proposal; the reviewer may accept less
        return result

    def _before_approved(self):
        contracts = self.contract_id | self.subcontract_id
        contracts._construction_lock()
        limit = 1 + self.company_id.nc_construction_overrun / 100.0
        for line in self.line_ids:
            # what the sheet is signed with: later work or a variation never rewrites it
            line.write({'previous_qty': line.item_id.accepted_qty, 'approved_qty': line.item_id.planned_qty})
        for line in self.line_ids:
            item = line.item_id
            if line.accepted_qty > 0 and not self.reversal_of_id and self.project_id.nc_require_inspection \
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
            line.write({'quantity': -source.accepted_qty})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': new.id, 'view_mode': 'form'}

    def _nc_print_kind_label(self):
        return self.env._('Site measurement')


class ConstructionMeasurementLine(models.Model):
    _name = 'ncollection.construction.measurement.line'
    _inherit = 'ncollection.construction.progress.line'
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
    currency_id = fields.Many2one(related='measurement_id.currency_id')
    quantity = fields.Float(string='Executed')
    accepted_qty = fields.Float(string='Accepted', digits='Product Unit', copy=False)
    contract_qty = fields.Float(string='Contract quantity', compute='_compute_progress', digits='Product Unit')
    previous_qty = fields.Float(string='Accepted before (approved)', readonly=True, digits='Product Unit', copy=False)
    before_qty = fields.Float(string='Previous', compute='_compute_progress', digits='Product Unit')
    before_percent = fields.Float(string='Previous %', compute='_compute_progress')
    allowed_qty = fields.Float(string='Still allowed', compute='_compute_progress', digits='Product Unit',
                               help="What this sheet may still add without a variation, "
                                    "the accepted overrun included.")
    cumulative_qty = fields.Float(string='To date', compute='_compute_progress', digits='Product Unit')
    cumulative_percent = fields.Float(string='To date %', compute='_compute_progress')
    remaining_qty = fields.Float(string='Remaining', compute='_compute_progress', digits='Product Unit')
    unit_price = fields.Float(string='Price', compute='_compute_amount', compute_sudo=True, digits='Product Price',
                              groups='ncollection_construction.group_price')
    amount = fields.Monetary(string='Value', compute='_compute_amount', compute_sudo=True,
                             groups='ncollection_construction.group_price')
    note = fields.Char()

    def _counted(self):
        """What the line adds: the accepted quantity once somebody accepted it, the executed one until then."""
        self.ensure_one()
        return self.accepted_qty if self.measurement_id.state in ('submitted', 'approved') else self.quantity

    @api.depends('quantity', 'accepted_qty', 'previous_qty', 'approved_qty', 'item_id', 'measurement_id.state')
    def _compute_progress(self):
        for line in self:
            signed, whole = line.measurement_id.state == 'approved', line._contract_quantity()
            limit = 1 + line.company_id.sudo().nc_construction_overrun / 100.0
            line.contract_qty = whole
            line.before_qty = line.previous_qty if signed else line.item_id.accepted_qty
            line.cumulative_qty = line.before_qty + line._counted()
            line.allowed_qty = max(whole * limit - line.before_qty, 0.0)
            line.remaining_qty = whole - line.cumulative_qty
            line.before_percent = 100.0 * line.before_qty / whole if whole else 0.0
            line.cumulative_percent = 100.0 * line.cumulative_qty / whole if whole else 0.0

    @api.depends('quantity', 'accepted_qty', 'item_id', 'measurement_id.date', 'measurement_id.state')
    def _compute_amount(self):
        for doc, lines in self.sudo().grouped('measurement_id').items():
            money = doc.currency_id or self.env.company.currency_id
            boq = doc.contract_id._boq_at(doc.date or fields.Date.context_today(self)) if doc.contract_id else False
            prices = {row.item_id: row.unit_price for row in boq.line_ids if row.item_id} if boq else {}
            for line in lines:
                line.unit_price = prices.get(line.item_id._origin, line.item_id.unit_price)
                line.amount = money.round(line._counted() * line.unit_price)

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
            document = line.measurement_id
            if line.quantity < 0 and not (document.reversal_of_id or document.is_correction):
                raise ValidationError(self.env._(
                    "A measured quantity cannot be negative. Mark the measurement as a correction to take work back."))
            if abs(line.accepted_qty) > abs(line.quantity) + 1e-6 or line.accepted_qty * line.quantity < 0:
                raise ValidationError(self.env._("More was accepted than was executed."))
