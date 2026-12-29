# -*- coding: utf-8 -*-
"""One printed layout and one workbook for every Construction document.

A document describes itself ONCE, as data (:meth:`_construction_payload`). The PDF (through the shared print engine:
letterhead, stamps, View = Print) and the Excel file are both drawn from that description, so they cannot disagree."""
from odoo import api, models
from odoo.exceptions import UserError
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

    # ------------------------------------------------------------------ the design it is printed in
    def _nc_professional_layout(self):
        # the layout is a view, which only administrators read: one technical key, nothing else
        company = (self.company_id if self else False) or self.env.company
        return company.sudo().external_report_layout_id.key == 'ncollection_branding.external_layout_nc'

    def _nc_print_lang(self):
        """The language Print Settings decide for this document, like every other document of the system."""
        DocType = self.env['ncollection.document.type']
        return DocType._nc_resolve_print_langs(self, DocType._nc_print_options(self, self.company_id),
                                               self.company_id.sudo())[0]

    def _nc_print_rtl(self):
        """The same answer the letterhead gives: Print Settings first, then the language of the document."""
        choice = self.env['ncollection.document.type']._nc_print_options(self, self.company_id)['direction']
        return choice == 'rtl' if choice in ('ltr', 'rtl') else self._rtl()

    def _priced(self):
        """The portal of a contract may show quantities only. The key only ever hides; what a user may see is decided
        by the groups of the fields."""
        return not self.env.context.get('nc_hide_prices')

    def _words(self, amount):
        if amount <= 0 or not self._priced():
            return ''
        try:
            return self.env['ncollection.amount.words'].convert(
                amount, self.currency_id, lang='ar' if (self.env.lang or '').startswith('ar') else 'en')
        except UserError:           # a currency without a wording: the figure is enough
            return ''

    def _construction_payload(self):
        """{title, number, state, meta, sections, totals, note, signatures}. Read as the user: a figure the user may
        not see raises Odoo's own access error instead of printing blank."""
        self.ensure_one()
        method = getattr(self, '_payload_%s' % self._name.rsplit('ncollection.construction.', 1)[1].replace('.', '_'))
        payload = {'title': self._nc_print_kind_label(), 'number': '', 'meta': [], 'sections': [], 'totals': [],
                   'note': '',
                   'currency': self.currency_id if 'currency_id' in self._fields else self.company_id.currency_id,
                   'signatures': [self.env._("Prepared by"), self.env._("Reviewed by"), self.env._("Approved by")]}
        payload.update(method())
        payload['meta'] = [(label, value) for label, value in payload['meta'] if value]
        if 'state' in self._fields:
            payload['state'] = dict(self._fields['state']._description_selection(self.env)).get(self.state)
            payload['meta'].append((self.env._("Status"), payload['state']))
        if any(column['type'] == 'money' for section in payload['sections'] for column in section['columns']) \
                or payload['totals']:
            payload['meta'].append((self.env._("Currency"), payload['currency'].name))
        if 'approval_log_ids' in self._fields:
            payload['approvals'] = [(log.step
                                     or dict(log._fields['decision']._description_selection(self.env))[log.decision],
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
        boq = self.boq_id or self.boq_ids[:1]
        return {
            'number': self.name, 'meta': [
                (self.env._("Subject"), self.title), (self.env._("Party"), self.partner_id.display_name),
                (self.env._("Project"), self.project_id.display_name),
                (self.env._("Party reference"), self.reference), (self.env._("Signed on"), self._day(self.date)),
                (self.env._("Start"), self._day(self.date_start)), (self.env._("End"), self._day(self.date_end)),
                (self.env._("Retention"), '%s%%' % self.retention_percent if self.retention_percent else ''),
                # not among the totals: it is part of the value, not added to it
                (self.env._("Agreed advance"),
                 self.currency_id.format(self.advance_amount) if self.advance_amount else ''),
                (self.env._("Advance recovery"),
                 '%s%%' % self.advance_recovery_percent if self.advance_recovery_percent else ''),
                (self.env._("Payment terms"), self.payment_term_id.name)],
            'sections': [boq._boq_section(price=True)] if boq else [],
            'totals': [(self.env._("Original value"), self.original_amount or boq.amount_total),
                       (self.env._("Approved variations"), self.variation_amount),
                       (self.env._("Contract value"), self.revised_amount)],
            'words': self._words(self.revised_amount),
            'html_note': self.terms, 'signatures': [self.env._("First party"), self.env._("Second party")]}

    def _boq_section(self, price):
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
        return {'title': '', 'columns': [text(self.env._("Code")), text(self.env._("Description")),
                                         text(self.env._("Unit")), qty(self.env._("Quantity"))]
                + ([money(self.env._("Price")), money(self.env._("Value"))] if price else []), 'rows': rows,
                'bold': bold}

    def _payload_boq(self):
        return {'number': self.name, 'meta': [
            (self.env._("Contract"), self.contract_id.display_name),
            (self.env._("Project"), self.project_id.display_name),
            (self.env._("Party"), self.contract_id.partner_id.display_name),
            (self.env._("Revision"), str(self.revision)),
            (self.env._("In force from"), self._day(self.effective_date))],
            'sections': [self._boq_section(price=True)], 'totals': [(self.env._("Total"), self.amount_total)],
            'note': self.note}

    def _payload_budget(self):
        kinds = dict(self.env['ncollection.construction.budget.line']._fields['kind']._description_selection(self.env))
        before = {}
        for line in self.previous_id.line_ids:
            before[line.item_id, line.kind] = before.get((line.item_id, line.kind), 0.0) + line.amount
        return {'number': self.name, 'meta': [
            (self.env._("Contract"), self.contract_id.display_name),
            (self.env._("Project"), self.project_id.display_name),
            (self.env._("Date"), self._day(self.date)), (self.env._("Previous version"), self.previous_id.name),
            (self.env._("What changed"), self.reason)],
            'sections': [{'title': '', 'columns': [text(self.env._("Code")), text(self.env._("Description")),
                                                   text(self.env._("Cost type")),
                                                   money(self.env._("Previous")), money(self.env._("Budget"))],
                          'rows': [[x.code, x.name, kinds[x.kind], before.get((x.item_id, x.kind)),
                                    x.amount] for x in self.line_ids]}],
            'totals': [(self.env._("Previous version"), self.previous_id.amount_total),
                       (self.env._("Total cost"), self.amount_total),
                       (self.env._("Change"), self.difference)]}

    def _payload_variation(self):
        contract = self.contract_id
        priced = self._priced()
        mine = self.amount_delta if self.state == 'approved' else 0.0
        others = contract.variation_amount - mine if priced else 0.0
        kinds = dict(self.line_ids._fields['change_type']._description_selection(self.env))
        return {'number': self.name, 'meta': [
            (self.env._("Subject"), self.title), (self.env._("Contract"), contract.display_name),
            (self.env._("Party"), contract.partner_id.display_name),
            (self.env._("Project"), self.project_id.display_name),
            (self.env._("Requested by"), self._selection_label('origin')),
            (self.env._("Consultant decision"), self.consultant_reference),
            (self.env._("Effective date"), self._day(self.effective_date)),
            (self.env._("Days added"), str(self.extension_days) if self.extension_days else '')],
            'sections': [{'title': '', 'columns': [text(self.env._("Code")), text(self.env._("Description")),
                                                   text(self.env._("Type of change")), text(self.env._("Unit")),
                                                   qty(self.env._("Before")), qty(self.env._("Change")),
                                                   qty(self.env._("After"))]
                          + ([money(self.env._("Price")), money(self.env._("Value"))] if priced else []),
                          'rows': [[x.item_id.code or x.code, x.item_id.name or x.name, kinds.get(x.change_type, ''),
                                    (x.item_id.uom_id or x.uom_id).name, x.before_qty, x.quantity_delta, x.after_qty]
                                   + ([x.unit_price if x.kind == 'new' or x.change_price else x.item_id.unit_price,
                                       x.amount_delta] if priced else []) for x in self.line_ids]}],
            'totals': [] if not priced else [
                (self.env._("Original value"), contract.original_amount),
                (self.env._("Other approved variations"), others),
                (self.env._("This variation"), self.amount_delta),
                (self.env._("Value after it"), contract.original_amount + others + self.amount_delta)],
            'note': self.reason,
            'signatures': [self.env._("Contractor"), self.env._("Consultant"), self.env._("Owner")]}

    def _payload_measurement(self):
        def described(x):
            return x.item_id.name + (' (%s)' % x.note if x.note and not quiet else '')
        # a subcontractor's own remarks are not for the owner's portal
        quiet = self.env.context.get('nc_portal') and self.subcontract_id
        return {'number': self.name, 'meta': [
            (self.env._("Contract"), self.contract_id.display_name),
            (self.env._("Project"), self.project_id.display_name),
            (self.env._("Done by subcontract"),
             '' if self.env.context.get('nc_portal') else self.subcontract_id.display_name),
            (self.env._("Period from"), self._day(self.date_from)), (self.env._("Period to"), self._day(self.date)),
            (self.env._("Measured by"), self.engineer_id.name), (self.env._("Place on site"), self.location),
            (self.env._("Correction"), self.env._("Yes") if self.is_correction else '')],
            'sections': [{'title': '',
                          'columns': [text(self.env._("Code")), text(self.env._("Description")),
                                      text(self.env._("Unit")), qty(self.env._("Contract")),
                                      qty(self.env._("Previous")), qty(self.env._("Executed")),
                                      qty(self.env._("Accepted")), qty(self.env._("To date")),
                                      percent(self.env._("To date %"))],
                          'rows': [[x.item_id.code, described(x),
                                    x.uom_id.name, x.contract_qty, x.before_qty, x.quantity, x.accepted_qty,
                                    x.cumulative_qty, x.cumulative_percent] for x in self.line_ids]}],
            'note': '' if quiet else self.note,
            'signatures': [self.env._("Site engineer"), self.env._("Quantity surveyor"), self.env._("Consultant")]}

    def _payload_certificate(self):
        owner, priced = self.direction == 'owner', self._priced()
        sections = [{'title': '', 'columns': [
            text(self.env._("Code")), text(self.env._("Description")), text(self.env._("Unit")),
            qty(self.env._("Contract")), qty(self.env._("Previous")), qty(self.env._("Current")),
            qty(self.env._("Cumulative")), percent(self.env._("Cumulative %")), qty(self.env._("Remaining"))]
            + ([money(self.env._("Price")), money(self.env._("Value"))] if priced else []),
            'rows': [[x.item_id.code, x.item_id.name + (' (%s)' % x.note if x.note else ''), x.uom_id.name,
                      x.contract_qty, x.before_qty, None if x.is_adjustment else x.quantity, x.cumulative_qty,
                      x.cumulative_percent, x.remaining_qty]
                     + ([None if x.is_adjustment else x.unit_price, x.amount] if priced else [])
                     for x in self.line_ids]}] if self.line_ids else []
        position = []
        if self.kind == 'progress' and priced:
            signed = self.state == 'approved'
            value = self.signed_contract_amount if signed else self.contract_id.revised_amount
            done = self.gross_amount + (self.signed_before_amount if signed else self.contract_id.certified_amount)
            money_text = self.currency_id.format
            position = [(self.env._("Contract value"), money_text(value)),
                        (self.env._("Certified to date"), money_text(done)),
                        (self.env._("Not certified yet"), money_text(value - done))]
        totals = [(self.env._("Work of this certificate"), self.gross_amount)] if self.kind == 'progress' \
            else [(self._selection_label('kind'), self.claim_amount)]
        if self.retention_amount:
            totals.append((self.env._("Retention %s%%", self.retention_percent), -self.retention_amount))
        if self.advance_amount:
            totals.append((self.env._("Advance recovered"), -self.advance_amount))
        totals += [(d.name, -d.amount) for d in self.deduction_ids]
        if self.tax_amount:
            totals.append((self.env._("Tax"), self.tax_amount))
        totals.append((self.env._("Net due"), self.net_amount))
        return {'words': self._words(self.net_amount), 'number': self.name, 'meta': [
            (self.env._("Contract"), self.contract_id.display_name),
            (self.env._("Party"), self.partner_id.display_name),
            (self.env._("Project"), self.project_id.display_name), (self.env._("Certificate no."), str(self.number)),
            (self.env._("Type"), self._selection_label('kind')),
            (self.env._("Period from"), self._day(self.date_from)),
            (self.env._("Period to"), self._day(self.date)),
            (self.env._("Final account"), self.env._("Yes") if self.is_final else ''),
            (self.env._("Correction"), self.env._("Yes") if self.is_correction else ''),
            *position], 'sections': sections, 'totals': totals if priced else [], 'note': self.note,
            'signatures': [self.env._("Contractor"), self.env._("Consultant"), self.env._("Owner")] if owner
            else [self.env._("Subcontractor"), self.env._("Project manager"), self.env._("Accounts")]}

    def _payload_itp(self):
        points = dict(self.env['ncollection.construction.itp.check']._fields['point']._description_selection(self.env))
        return {'number': '%s v%s' % (self.code, self.version), 'meta': [
            (self.env._("Plan"), self.name), (self.env._("Project"), self.project_id.display_name),
            (self.env._("Specification"), self.specification),
            (self.env._("Specification revision"), self.specification_revision),
            (self.env._("Consultant"), self.consultant_id.display_name)],
            'sections': [{'title': '', 'columns': [text(self.env._("Code")), text(self.env._("Check")),
                                                   text(self.env._("Acceptance criteria")),
                                                   text(self.env._("Point"))],
                          'rows': [[x.code, x.name, x.criteria, points[x.point]] for x in self.check_ids]}]}

    def _payload_inspection(self):
        field = self.env['ncollection.construction.inspection.check']._fields['result']
        results = dict(field._description_selection(self.env))
        return {'number': self.name, 'meta': [
            (self.env._("Project"), self.project_id.display_name),
            (self.env._("Inspected"), self._selection_label('scope')),
            (self.env._("Work item"), self.item_id.display_name), (self.env._("Activity"), self.task_id.display_name),
            (self.env._("Phase"), self.milestone_id.display_name),
            (self.env._("Material"), self.product_id.display_name),
            (self.env._("Plan"), self.itp_id.display_name), (self.env._("Date"), self._day(self.date)),
            (self.env._("Inspector"), self.inspector_id.name),
            (self.env._("Second inspection of"), self.reinspection_of_id.name),
            (self.env._("Consultant decision"), self._selection_label('consultant_decision'))],
            'sections': [{'title': '', 'columns': [text(self.env._("Code")), text(self.env._("Check")),
                                                   text(self.env._("Acceptance criteria")),
                                                   text(self.env._("Measured")), text(self.env._("Result")),
                                                   text(self.env._("Note"))],
                          'rows': [[x.code, x.name, x.criteria, x.measured, results.get(x.result, ''),
                                    x.note] for x in self.check_ids]}],
            'note': self.note,
            'signatures': [self.env._("Site engineer"), self.env._("Quality engineer"), self.env._("Consultant")]}

    def _payload_ncr(self):
        return {'number': self.number, 'meta': [
            (self.env._("What is wrong"), self.name), (self.env._("Project"), self.project_id.display_name),
            (self.env._("Inspection"), self.inspection_id.name),
            (self.env._("Work item"), self.item_id.display_name),
            (self.env._("Severity"), self._selection_label('severity')),
            (self.env._("Date"), self._day(self.date)), (self.env._("Due"), self._day(self.due_date)),
            (self.env._("Responsible"), self.responsible_id.name),
            (self.env._("Verified by"), self.verified_by_id.name),
            (self.env._("Closed on"), self._day(self.closed_on))],
            'sections': [{'title': '', 'columns': [text(self.env._("Action")), text(self.env._("Description")),
                                                   {'label': self.env._("Done on"), 'type': 'date'}],
                          'rows': [[self.env._("Root cause"), self.root_cause, None],
                                   [self.env._("Corrective"), self.corrective_action, self.corrective_done],
                                   [self.env._("Preventive"), self.preventive_action, self.preventive_done]]}],
            'signatures': [self.env._("Responsible"), self.env._("Quality engineer"), self.env._("Consultant")]}

    def _payload_material_request(self):
        return {'number': self.name, 'meta': [
            (self.env._("Project"), self.project_id.display_name), (self.env._("Date"), self._day(self.date)),
            (self.env._("Needed on site"), self._day(self.date_needed)),
            (self.env._("Requested by"), self.requested_by_id.name)],
            'sections': [{'title': '',
                          'columns': [text(self.env._("Material")), text(self.env._("Work item")),
                                      text(self.env._("Unit")), qty(self.env._("Requested")),
                                      qty(self.env._("Ordered")), qty(self.env._("Received"))],
                          'rows': [[x.product_id.display_name, x.item_id.display_name, x.uom_id.name, x.quantity,
                                    x.ordered_qty,
                                    x.received_qty] for x in self.line_ids]}], 'note': self.note}

    def _payload_material_move(self):
        return {'title': '%s: %s' % (self._nc_print_kind_label(), self._selection_label('kind')), 'number': self.name,
                'meta': [
            (self.env._("Project"), self.project_id.display_name), (self.env._("Date"), self._day(self.date)),
            (self.env._("Stock transfer"), self.picking_name),
            (self.env._("Issued to"), self.subcontract_id.partner_id.display_name)],
            'sections': [{'title': '',
                          'columns': [text(self.env._("Material")), text(self.env._("Work item")),
                                      text(self.env._("Unit")), qty(self.env._("Quantity"))],
                          'rows': [[x.product_id.display_name, x.item_id.display_name, x.uom_id.name, x.quantity]
                                   for x in self.line_ids]}],
            'note': self.note,
            'signatures': [self.env._("Storekeeper"), self.env._("Received by"), self.env._("Approved by")]}

    def _payload_custody(self):
        rows = [[self._day(p.date), self.env._("Paid out") if p.payment_type == 'outbound' else self.env._("Returned"),
                 p.name,
                 p.amount if p.payment_type == 'outbound' else -p.amount]
                for p in self.sudo().payment_ids.filtered(lambda p: p.state in ('in_process', 'paid'))]
        if self.is_opening:
            rows.append([self._day(self.date), self.env._("Opening balance"), '', self.amount])
        rows += [[self._day(e.date), e.title, e.name, -e.amount_total]
                 for e in self.expense_ids.filtered(lambda e: e.state == 'approved').sorted('date')]
        return {'number': self.name, 'meta': [
            (self.env._("Holder"), self.partner_id.display_name),
            (self.env._("Holder type"), self._selection_label('holder_type')),
            (self.env._("Site"), self.site),
            (self.env._("Project"), self.project_id.display_name), (self.env._("Purpose"), self.purpose),
            (self.env._("Date"), self._day(self.date)),
            (self.env._("Settle by"), self._day(self.due_date))],
            'sections': [{'title': '',
                          'columns': [text(self.env._("Date")), text(self.env._("Movement")),
                                      text(self.env._("Document")), money(self.env._("Amount"))],
                          'rows': rows}],
            'totals': [(self.env._("Amount"), self.amount), (self.env._("Settled"), self.spent_amount),
                       (self.env._("Returned"), self.returned_amount),
                       (self.env._("Balance"), self.balance)],
            'signatures': [self.env._("Holder"), self.env._("Accountant"), self.env._("Approved by")]}

    def _payload_expense(self):
        field = self.env['ncollection.construction.expense.line']._fields['kind']
        kinds = dict(field._description_selection(self.env))
        return {'number': self.name, 'meta': [
            (self.env._("Description"), self.title), (self.env._("Project"), self.project_id.display_name),
            (self.env._("Date"), self._day(self.date)),
            (self.env._("Paid from"), self._selection_label('funding')), (self.env._("Custody"), self.custody_id.name),
            (self.env._("Holder"), self.custody_id.partner_id.display_name),
            (self.env._("Paid to"), self.partner_id.display_name),
            (self.env._("Receipt number"), self.reference)],
            'sections': [{'title': '', 'columns': [text(self.env._("Description")), text(self.env._("Cost type")),
                                                   text(self.env._("Work item")),
                                                   money(self.env._("Amount"))],
                          'rows': [[x.name, kinds[x.kind], x.item_id.display_name, x.amount] for x in self.line_ids]}],
            'totals': [(self.env._("Tax"), self.amount_tax), (self.env._("Total"), self.amount_total)]}

    def _payload_payment_request(self):
        source = self.certificate_id or self.expense_id or self.custody_id or self.move_id
        return {'number': self.name, 'meta': [
            (self.env._("Pay to"), self.partner_id.display_name), (self.env._("Type"), self._selection_label('kind')),
            (self.env._("Project"), self.project_id.display_name), (self.env._("Purpose"), self.purpose),
            (self.env._("Date"), self._day(self.date)),
            (self.env._("Due"), self._day(self.due_date)), (self.env._("Contract"), self.contract_id.display_name),
            (self.env._("Source document"), source.display_name), (self.env._("Bill"), self.bill_id.sudo().name)],
            'totals': [(self.env._("Still owed"), self.residual_amount), (self.env._("Paid"), self.paid_amount),
                       (self.env._("Requested"), self.amount)], 'words': self._words(self.amount),
            'signatures': [self.env._("Site"), self.env._("Project"), self.env._("Finance"),
                           self.env._("Senior management")]}
