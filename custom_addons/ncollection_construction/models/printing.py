# -*- coding: utf-8 -*-
"""One printed layout and one workbook for every Construction document.

A document describes itself ONCE, as data (:meth:`_construction_payload`). The PDF (through the shared print engine:
letterhead, stamps, View = Print) and the Excel file are both drawn from that description, so they cannot disagree."""
from odoo import api, fields, models
from odoo.tools import format_date


def money(label, key=None):
    return {'label': label, 'type': 'money'}


def qty(label):
    return {'label': label, 'type': 'qty'}


def text(label):
    return {'label': label, 'type': 'text'}


def percent(label):
    return {'label': label, 'type': 'percent'}


class ConstructionPrintable(models.AbstractModel):
    _name = 'ncollection.construction.printable'
    _description = 'Construction printed document'

    _nc_report = None

    def _nc_print_report(self):
        return self.env.ref(self._nc_report)

    def action_nc_xlsx(self):
        self.ensure_one()
        self.check_access('read')
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/ncollection/construction/document/%s/%d/xlsx' % (self._name, self.id)}

    def _construction_payload(self):
        """{title, number, state, meta, sections, totals, note, signatures}. Read as the user: a figure the user may
        not see raises Odoo's own access error instead of printing blank."""
        self.ensure_one()
        method = getattr(self, '_payload_%s' % self._name.rsplit('ncollection.construction.', 1)[1].replace('.', '_'))
        payload = {'title': self._nc_print_kind_label(), 'number': '', 'meta': [], 'sections': [], 'totals': [], 'note': '',
                   'currency': self.currency_id if 'currency_id' in self._fields else self.company_id.currency_id,
                   'signatures': [self.env._("Prepared by"), self.env._("Reviewed by"), self.env._("Approved by")]}
        payload.update(method())
        payload['meta'] = [(label, value) for label, value in payload['meta'] if value]
        if 'state' in self._fields:
            payload['state'] = dict(self._fields['state']._description_selection(self.env)).get(self.state)
        if 'approval_log_ids' in self._fields:
            payload['approvals'] = [(log.step or dict(log._fields['decision']._description_selection(self.env))[log.decision],
                                     log.user_id.name, format_date(self.env, log.create_date.date()))
                                    for log in self.approval_log_ids.sorted('id')
                                    if log.round == self.approval_round and log.decision == 'approved']
        return payload

    def _show(self, value, kind, currency):
        """One cell as printed."""
        if value is None or value is False:
            return ''
        if kind == 'money':
            return self.env['ir.qweb.field.float'].value_to_html(value, {'precision': currency.decimal_places})
        if kind == 'qty':
            digits = self.env['decimal.precision'].precision_get('Product Unit')
            return self.env['ir.qweb.field.float'].value_to_html(value, {'precision': digits})
        if kind == 'percent':
            return '%s%%' % self.env['ir.qweb.field.float'].value_to_html(value, {'precision': 2})
        if kind == 'date':
            return format_date(self.env, value)
        return value

    @api.model
    def _rtl(self):
        return self.env['res.lang']._get_data(code=self.env.lang or 'en_US').direction == 'rtl'

    def _selection_label(self, name):
        return dict(self._fields[name]._description_selection(self.env)).get(self[name], '')

    def _day(self, value):
        return format_date(self.env, value) if value else ''

    # ------------------------------------------------------------------ the documents
    def _payload_contract(self):
        _ = self.env._
        boq = self.boq_id or self.boq_ids[:1]
        return {
            'number': self.name, 'meta': [
                (_("Subject"), self.title), (_("Party"), self.partner_id.display_name), (_("Project"), self.project_id.display_name),
                (_("Party reference"), self.reference), (_("Signed on"), self._day(self.date)),
                (_("Start"), self._day(self.date_start)), (_("End"), self._day(self.date_end)),
                (_("Retention"), '%s%%' % self.retention_percent if self.retention_percent else ''),
                (_("Advance recovery"), '%s%%' % self.advance_recovery_percent if self.advance_recovery_percent else ''),
                (_("Payment terms"), self.payment_term_id.name)],
            'sections': [boq._boq_section(price=True)] if boq else [],
            'totals': [(_("Original value"), self.original_amount or boq.amount_total), (_("Approved variations"), self.variation_amount),
                       (_("Contract value"), self.revised_amount), (_("Agreed advance"), self.advance_amount)],
            'html_note': self.terms, 'signatures': [_("First party"), _("Second party")]}

    def _boq_section(self, price):
        _ = self.env._
        rows, bold = [], []

        def walk(lines, depth):
            for line in lines.sorted(lambda x: (x.sequence, x.id)):
                item = line.kind == 'item'
                if not item:
                    bold.append(len(rows))
                rows.append([line.code, '\u2003' * depth + line.name, line.uom_id.name if item else '',
                             line.quantity if item else None]
                            + ([line.unit_price if item else None, line.amount] if price else []))
                walk(line.child_ids, depth + 1)
        walk(self.line_ids.filtered(lambda x: not x.parent_id), 0)
        return {'title': '', 'columns': [text(_("Code")), text(_("Description")), text(_("Unit")), qty(_("Quantity"))]
                + ([money(_("Price")), money(_("Value"))] if price else []), 'rows': rows, 'bold': bold}

    def _payload_boq(self):
        _ = self.env._
        return {'number': self.name, 'meta': [
            (_("Contract"), self.contract_id.display_name), (_("Project"), self.project_id.display_name),
            (_("Party"), self.contract_id.partner_id.display_name), (_("Revision"), str(self.revision)),
            (_("In force from"), self._day(self.effective_date))],
            'sections': [self._boq_section(price=True)], 'totals': [(_("Total"), self.amount_total)], 'note': self.note}

    def _payload_budget(self):
        _ = self.env._
        kinds = dict(self.env['ncollection.construction.budget.line']._fields['kind']._description_selection(self.env))
        before = {}
        for line in self.previous_id.line_ids:
            before[line.item_id, line.kind] = before.get((line.item_id, line.kind), 0.0) + line.amount
        return {'number': self.name, 'meta': [
            (_("Contract"), self.contract_id.display_name), (_("Project"), self.project_id.display_name),
            (_("Date"), self._day(self.date)), (_("Previous version"), self.previous_id.name), (_("What changed"), self.reason)],
            'sections': [{'title': '', 'columns': [text(_("Code")), text(_("Description")), text(_("Cost type")),
                                                   money(_("Previous")), money(_("Budget"))],
                          'rows': [[x.code, x.name, kinds[x.kind], before.get((x.item_id, x.kind)), x.amount] for x in self.line_ids]}],
            'totals': [(_("Previous version"), self.previous_id.amount_total), (_("Total cost"), self.amount_total),
                       (_("Change"), self.difference)]}

    def _payload_variation(self):
        _ = self.env._
        contract = self.contract_id
        approved = self.state == 'approved'
        others = contract.variation_amount - (self.amount_delta if approved else 0.0)
        return {'number': self.name, 'meta': [
            (_("Subject"), self.title), (_("Contract"), contract.display_name), (_("Party"), contract.partner_id.display_name),
            (_("Project"), self.project_id.display_name), (_("Requested by"), self._selection_label('origin')),
            (_("Consultant decision"), self.consultant_reference), (_("Effective date"), self._day(self.effective_date)),
            (_("Days added"), str(self.extension_days) if self.extension_days else '')],
            'sections': [{'title': '', 'columns': [text(_("Code")), text(_("Description")), text(_("Unit")),
                                                   qty(_("Quantity change")), money(_("Price")), money(_("Value"))],
                          'rows': [[x.item_id.code or x.code, x.item_id.name or x.name, (x.item_id.uom_id or x.uom_id).name,
                                    x.quantity_delta, x.unit_price if x.kind == 'new' or x.change_price else x.item_id.unit_price,
                                    x.amount_delta] for x in self.line_ids]}],
            'totals': [(_("Original value"), contract.original_amount), (_("Other approved variations"), others),
                       (_("This variation"), self.amount_delta),
                       (_("Value after it"), contract.original_amount + others + self.amount_delta)], 'note': self.reason,
            'signatures': [_("Contractor"), _("Consultant"), _("Owner")]}

    def _payload_measurement(self):
        _ = self.env._
        return {'number': self.name, 'meta': [
            (_("Contract"), self.contract_id.display_name), (_("Project"), self.project_id.display_name),
            (_("Done by subcontract"), self.subcontract_id.display_name), (_("Date"), self._day(self.date)),
            (_("Measured by"), self.engineer_id.name), (_("Place on site"), self.location)],
            'sections': [{'title': '', 'columns': [text(_("Code")), text(_("Description")), text(_("Unit")), qty(_("Executed")),
                                                   qty(_("Accepted")), text(_("Note"))],
                          'rows': [[x.item_id.code, x.item_id.name, x.uom_id.name, x.quantity, x.accepted_qty, x.note]
                                   for x in self.line_ids]}], 'note': self.note,
            'signatures': [_("Site engineer"), _("Quantity surveyor"), _("Consultant")]}

    def _payload_certificate(self):
        _ = self.env._
        owner = self.direction == 'owner'
        sections = [{'title': '', 'columns': [
            text(_("Code")), text(_("Description")), text(_("Unit")), qty(_("Contract")), qty(_("Previous")), qty(_("Current")),
            qty(_("Cumulative")), qty(_("Remaining")), money(_("Price")), money(_("Value"))],
            'rows': [[x.item_id.code, x.item_id.name + (' (%s)' % x.note if x.note else ''), x.uom_id.name, x.contract_qty,
                      x.before_qty, None if x.is_adjustment else x.quantity, x.cumulative_qty, x.remaining_qty,
                      None if x.is_adjustment else x.unit_price, x.amount] for x in self.line_ids]}] if self.line_ids else []
        totals = [(_("Work of this certificate"), self.gross_amount)] if self.kind == 'progress' \
            else [(self._selection_label('kind'), self.claim_amount)]
        if self.retention_amount:
            totals.append((_("Retention %s%%", self.retention_percent), -self.retention_amount))
        if self.advance_amount:
            totals.append((_("Advance recovered"), -self.advance_amount))
        totals += [(d.name, -d.amount) for d in self.deduction_ids]
        if self.tax_amount:
            totals.append((_("Tax"), self.tax_amount))
        totals.append((_("Net due"), self.net_amount))
        return {'number': self.name, 'meta': [
            (_("Contract"), self.contract_id.display_name), (_("Party"), self.partner_id.display_name),
            (_("Project"), self.project_id.display_name), (_("Certificate no."), str(self.number)),
            (_("Type"), self._selection_label('kind')), (_("Period from"), self._day(self.date_from)),
            (_("Period to"), self._day(self.date)), (_("Final account"), _("Yes") if self.is_final else '')],
            'sections': sections, 'totals': totals, 'note': self.note,
            'signatures': [_("Contractor"), _("Consultant"), _("Owner")] if owner
            else [_("Subcontractor"), _("Project manager"), _("Accounts")]}

    def _payload_itp(self):
        _ = self.env._
        points = dict(self.env['ncollection.construction.itp.check']._fields['point']._description_selection(self.env))
        return {'number': '%s v%s' % (self.code, self.version), 'meta': [
            (_("Plan"), self.name), (_("Project"), self.project_id.display_name), (_("Specification"), self.specification),
            (_("Specification revision"), self.specification_revision), (_("Consultant"), self.consultant_id.display_name)],
            'sections': [{'title': '', 'columns': [text(_("Code")), text(_("Check")), text(_("Acceptance criteria")), text(_("Point"))],
                          'rows': [[x.code, x.name, x.criteria, points[x.point]] for x in self.check_ids]}]}

    def _payload_inspection(self):
        _ = self.env._
        results = dict(self.env['ncollection.construction.inspection.check']._fields['result']._description_selection(self.env))
        return {'number': self.name, 'meta': [
            (_("Project"), self.project_id.display_name), (_("Inspected"), self._selection_label('scope')),
            (_("Work item"), self.item_id.display_name), (_("Activity"), self.task_id.display_name),
            (_("Phase"), self.milestone_id.display_name), (_("Material"), self.product_id.display_name),
            (_("Plan"), self.itp_id.display_name), (_("Date"), self._day(self.date)), (_("Inspector"), self.inspector_id.name),
            (_("Second inspection of"), self.reinspection_of_id.name),
            (_("Consultant decision"), self._selection_label('consultant_decision'))],
            'sections': [{'title': '', 'columns': [text(_("Code")), text(_("Check")), text(_("Acceptance criteria")),
                                                   text(_("Measured")), text(_("Result")), text(_("Note"))],
                          'rows': [[x.code, x.name, x.criteria, x.measured, results.get(x.result, ''), x.note] for x in self.check_ids]}],
            'note': self.note, 'signatures': [_("Site engineer"), _("Quality engineer"), _("Consultant")]}

    def _payload_ncr(self):
        _ = self.env._
        return {'number': self.number, 'meta': [
            (_("What is wrong"), self.name), (_("Project"), self.project_id.display_name), (_("Inspection"), self.inspection_id.name),
            (_("Work item"), self.item_id.display_name), (_("Severity"), self._selection_label('severity')),
            (_("Date"), self._day(self.date)), (_("Due"), self._day(self.due_date)), (_("Responsible"), self.responsible_id.name),
            (_("Verified by"), self.verified_by_id.name), (_("Closed on"), self._day(self.closed_on))],
            'sections': [{'title': '', 'columns': [text(_("Action")), text(_("Description")), {'label': _("Done on"), 'type': 'date'}],
                          'rows': [[_("Root cause"), self.root_cause, None],
                                   [_("Corrective"), self.corrective_action, self.corrective_done],
                                   [_("Preventive"), self.preventive_action, self.preventive_done]]}],
            'signatures': [_("Responsible"), _("Quality engineer"), _("Consultant")]}

    def _payload_material_request(self):
        _ = self.env._
        return {'number': self.name, 'meta': [
            (_("Project"), self.project_id.display_name), (_("Date"), self._day(self.date)),
            (_("Needed on site"), self._day(self.date_needed)), (_("Requested by"), self.requested_by_id.name)],
            'sections': [{'title': '', 'columns': [text(_("Material")), text(_("Work item")), text(_("Unit")), qty(_("Requested")),
                                                   qty(_("Ordered")), qty(_("Received"))],
                          'rows': [[x.product_id.display_name, x.item_id.display_name, x.uom_id.name, x.quantity, x.ordered_qty,
                                    x.received_qty] for x in self.line_ids]}], 'note': self.note}

    def _payload_material_move(self):
        _ = self.env._
        return {'title': '%s: %s' % (self._nc_print_kind_label(), self._selection_label('kind')), 'number': self.name, 'meta': [
            (_("Project"), self.project_id.display_name), (_("Date"), self._day(self.date)),
            (_("Stock transfer"), self.picking_name), (_("Issued to"), self.subcontract_id.partner_id.display_name)],
            'sections': [{'title': '', 'columns': [text(_("Material")), text(_("Work item")), text(_("Unit")), qty(_("Quantity"))],
                          'rows': [[x.product_id.display_name, x.item_id.display_name, x.uom_id.name, x.quantity]
                                   for x in self.line_ids]}],
            'note': self.note, 'signatures': [_("Storekeeper"), _("Received by"), _("Approved by")]}

    def _payload_custody(self):
        _ = self.env._
        rows = [[self._day(p.date), _("Paid out") if p.payment_type == 'outbound' else _("Returned"), p.name,
                 p.amount if p.payment_type == 'outbound' else -p.amount]
                for p in self.sudo().payment_ids.filtered(lambda p: p.state in ('in_process', 'paid'))]
        if self.is_opening:
            rows.append([self._day(self.date), _("Opening balance"), '', self.amount])
        rows += [[self._day(e.date), e.title, e.name, -e.amount_total]
                 for e in self.expense_ids.filtered(lambda e: e.state == 'approved').sorted('date')]
        return {'number': self.name, 'meta': [
            (_("Holder"), self.partner_id.display_name), (_("Holder type"), self._selection_label('holder_type')), (_("Site"), self.site),
            (_("Project"), self.project_id.display_name), (_("Purpose"), self.purpose), (_("Date"), self._day(self.date)),
            (_("Settle by"), self._day(self.due_date))],
            'sections': [{'title': '', 'columns': [text(_("Date")), text(_("Movement")), text(_("Document")), money(_("Amount"))],
                          'rows': rows}],
            'totals': [(_("Amount"), self.amount), (_("Settled"), self.spent_amount), (_("Returned"), self.returned_amount),
                       (_("Balance"), self.balance)], 'signatures': [_("Holder"), _("Accountant"), _("Approved by")]}

    def _payload_expense(self):
        _ = self.env._
        kinds = dict(self.env['ncollection.construction.expense.line']._fields['kind']._description_selection(self.env))
        return {'number': self.name, 'meta': [
            (_("Description"), self.title), (_("Project"), self.project_id.display_name), (_("Date"), self._day(self.date)),
            (_("Paid from"), self._selection_label('funding')), (_("Custody"), self.custody_id.name),
            (_("Holder"), self.custody_id.partner_id.display_name), (_("Paid to"), self.partner_id.display_name),
            (_("Receipt number"), self.reference)],
            'sections': [{'title': '', 'columns': [text(_("Description")), text(_("Cost type")), text(_("Work item")), money(_("Amount"))],
                          'rows': [[x.name, kinds[x.kind], x.item_id.display_name, x.amount] for x in self.line_ids]}],
            'totals': [(_("Tax"), self.amount_tax), (_("Total"), self.amount_total)]}

    def _payload_payment_request(self):
        _ = self.env._
        source = self.certificate_id or self.expense_id or self.custody_id or self.move_id
        return {'number': self.name, 'meta': [
            (_("Pay to"), self.partner_id.display_name), (_("Type"), self._selection_label('kind')),
            (_("Project"), self.project_id.display_name), (_("Purpose"), self.purpose), (_("Date"), self._day(self.date)),
            (_("Due"), self._day(self.due_date)), (_("Contract"), self.contract_id.display_name),
            (_("Source document"), source.display_name), (_("Bill"), self.bill_id.sudo().name)],
            'totals': [(_("Still owed"), self.residual_amount), (_("Requested"), self.amount), (_("Paid"), self.paid_amount)],
            'signatures': [_("Site"), _("Project"), _("Finance"), _("Senior management")]}


class ConstructionReportPrint(models.TransientModel):
    """What a report is printed from: the filters, never the figures. The figures are read again as the user."""
    _name = 'ncollection.construction.report.print'
    _description = 'Construction report printout'

    kind = fields.Char(required=True)
    filters = fields.Json()
