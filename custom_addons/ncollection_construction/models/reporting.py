# -*- coding: utf-8 -*-
"""Every Construction report: one method per report, one shape, three outputs (screen, PDF, Excel).

    {'title', 'help', 'columns': [{'label', 'type'}], 'rows': [{'cells': [...], 'currency': id, 'open': {model, id}}],
     'totals': [{'currency', 'cells'}], 'kpis': [...], 'alerts': [...]}

* The projects are searched AS THE USER, so membership and company decide what exists. The figures of those projects
  are then read by the server, so a total never silently drops a line; what a role may not see (price, cost) is
  refused per report.
* Amounts are in the currency named on their row and are totalled per currency. Nothing converts silently: figures
  marked "company currency" use Odoo's rate of the cut-off date.
* ``date_to`` is the cut-off. Approved documents only, unless the report says otherwise."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date


T, M, Q, P, D, N = 'text', 'money', 'qty', 'percent', 'date', 'int'


class ConstructionReport(models.AbstractModel):
    _name = 'ncollection.construction.report'
    _description = 'Construction reports'

    # name: (label, group, which date filter it uses)
    @api.model
    def _catalogue(self):
        price, cost, reader = 'group_price', 'group_cost', 'group_reader'
        return {
            'overview': (self.env._("Portfolio overview"), 'group_cost'), 'progress': (self.env._("Progress"), reader),
            'comparison': (self.env._("Project comparison"), cost),
            'contracts': (self.env._("Contract summary"), price),
            'boq': (self.env._("BOQ and quantities"), price),
            'certificates': (self.env._("Certified and paid"), price),
            'parties': (self.env._("Owner against subcontractors"), price),
            'subcontracts': (self.env._("Subcontract commitments"), price),
            'balances': (self.env._("Retention and advances"), price),
            'advances': (self.env._("Advance recovery"), price),
            'overdue': (self.env._("Overdue payments"), price),
            'procurement': (self.env._("Material plan and purchasing"), reader),
            'consumption': (self.env._("Material movements"), reader),
            'costs': (self.env._("Cost centre: budget against actual"), cost),
            'cost_lines': (self.env._("Cost documents"), cost),
            'forecast': (self.env._("Commitments and forecast at completion"), cost),
            'cashflow': (self.env._("Cash flow"), cost),
            'variations': (self.env._("Variations"), price), 'quality': (self.env._("Quality"), reader),
            'profitability': (self.env._("Profitability"), cost), 'custodies': (self.env._("Custodies"), cost),
            'payments': (self.env._("Payment requests"), cost)}

    @api.model
    def _allowed(self, kind):
        entry = self._catalogue().get(kind)
        if not entry:
            raise UserError(self.env._("Unknown report."))
        user = self.env.user
        return user.has_group('ncollection_construction.group_reader') \
            and user.has_group('ncollection_construction.%s' % entry[1])

    @api.model
    def catalogue(self):
        """The reports this user may open."""
        return [{'kind': kind, 'label': label} for kind,
                (label, _group) in self._catalogue().items() if self._allowed(kind)]

    @api.model
    def options(self):
        """What the filters may offer: the user's own projects and the parties of those projects."""
        if not self.env.user.has_group('ncollection_construction.group_reader'):
            raise AccessError(self.env._("Your Construction role does not allow this."))
        self.env['ncollection.construction.contract'].check_access('read')
        projects = self._projects({})
        parties = self._seen(projects.sudo().nc_contract_ids).partner_id
        return {'reports': self.catalogue(), 'projects': [{'id': p.id, 'name': p.display_name} for p in projects],
                'partners': [{'id': p.id, 'name': p.display_name} for p in parties.sorted('display_name')],
                'export': self.env.user.has_group('base.group_allow_export')}

    @api.model
    def _clean(self, filters):
        filters = filters if isinstance(filters, dict) else {}

        def ids(name):
            value = filters.get(name) or []
            return [int(v) for v in value if str(v).isdigit()][:500] if isinstance(value, list) else []

        def day(name):
            try:
                return fields.Date.to_date(filters.get(name)) if filters.get(name) else None
            except (ValueError, TypeError):
                raise UserError(self.env._("Enter a valid date.")) from None
        status = filters.get('status')
        return {'project_ids': ids('project_ids'), 'partner_ids': ids('partner_ids'), 'date_from': day('date_from'),
                'date_to': day('date_to') or fields.Date.context_today(self),
                'status': status if status in ('draft', 'submitted', 'approved', 'completed', 'closed', 'rejected',
                                               'cancelled') else None}

    @api.model
    def _projects(self, options):
        domain = [('is_construction', '=', True), ('company_id', 'in', self.env.companies.ids)]
        if options.get('project_ids'):
            domain.append(('id', 'in', options['project_ids']))
        return self.env['project.project'].search(domain)

    @api.model
    def run(self, kind, filters=None):
        if not self._allowed(kind):
            raise AccessError(self.env._("Your Construction role does not allow this report."))
        # the plan too: figures are read by the server
        self.env['ncollection.construction.contract'].check_access('read')
        options = self._clean(filters)
        projects = self._projects(options).sudo()
        columns, rows, text = getattr(self, '_report_%s' % kind)(projects, options)
        extra = {}
        if isinstance(rows, dict):
            extra, rows = {k: v for k, v in rows.items() if k != 'rows'}, rows['rows']
        # what is owed to us and what we owe are totalled apart: one total per value of the 'split' column
        split, totals = extra.pop('split', None), {}
        for row in rows:
            side = row['cells'][split] if split is not None else None
            bucket = totals.setdefault((row.get('currency'), side), [0.0] * len(columns))
            for index, column in enumerate(columns):
                if column['type'] == M and column.get('sum', True):
                    bucket[index] += row['cells'][index] or 0.0
        summed = any(c['type'] == M and c.get('sum', True) for c in columns)
        currencies = {c.id: {'name': c.name, 'digits': c.decimal_places, 'symbol': c.symbol} for c in self.env[
            'res.currency'].with_context(active_test=False).browse({r['currency'] for r in rows if r.get('currency')})}
        return {'kind': kind, 'title': self._catalogue()[kind][0], 'help': text, 'columns': columns, 'rows': rows,
                'totals': [{'currency': currency, 'cells': [
                    cells[i] if c['type'] == M and c.get('sum', True) else side if i == split else None
                    for i, c in enumerate(columns)]} for (currency, side), cells in totals.items()]
                if summed and rows else [],
                'currencies': currencies, 'date_from': str(options['date_from'] or ''),
                'date_to': str(options['date_to']),
                'projects': [p.display_name for p in projects] if options['project_ids'] else [],
                'export': self.env.user.has_group('base.group_allow_export'), **extra}

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _c(label, kind=T, **extra):
        return {'label': label, 'type': kind, **extra}

    @staticmethod
    def _row(cells, currency=None, record=None):
        return {'cells': cells, 'currency': currency.id if currency else None,
                'open': {'model': record._name, 'id': record.id} if record else None}

    @api.model
    def _shown(self, value, kind, digits):
        """One cell as printed."""
        if value is None or value is False:
            return ''
        if kind in (M, Q, P):
            shown = self.env['ir.qweb.field.float'].value_to_html(value, {'precision': digits if kind == M else 2})
            return '%s%%' % shown if kind == P else shown
        return format_date(self.env, value) if kind == D else value

    def _seen(self, contracts):
        """The contracts this user may open: one that names its users is listed for them only. The totals of a project
        still hold it."""
        return self.env['ncollection.construction.contract'].search([('id', 'in', contracts.ids)]).sudo()

    def _contracts(self, projects, options, direction=None):
        contracts = self._seen(projects.nc_contract_ids).filtered(
            lambda c: c.state == options['status'] if options['status'] else c._is_live())
        if direction:
            contracts = contracts.filtered(lambda c: c.direction == direction)
        if options['partner_ids']:
            contracts = contracts.filtered(lambda c: c.partner_id.id in options['partner_ids'])
        return contracts

    def _within(self, day, options):
        return bool(day) and day <= options['date_to'] and (not options['date_from'] or day >= options['date_from'])

    def _direction(self, value):
        field = self.env['ncollection.construction.contract']._fields['direction']
        return dict(field._description_selection(self.env))[value]

    def _state(self, record, name='state'):
        return dict(record._fields[name]._description_selection(self.env)).get(record[name], '')

    # ------------------------------------------------------------------ reports
    def _report_overview(self, projects, options):
        c, rows, kpis, alerts = self._c, [], {}, []
        Cost = self.env['ncollection.construction.cost'].sudo()
        for project in projects:
            figures, currency = Cost._summary(project, options['date_to']), project.company_id.currency_id
            rows.append(self._row([
                project.nc_code, project.name,
                dict(project._fields['nc_stage']._description_selection(self.env))[project.nc_stage],
                project.nc_progress_planned, project.nc_progress_actual, figures['revised'], figures['certified'],
                figures['actual'], figures['forecast'] if figures['forecast_known'] else None,
                figures['forecast_margin'] if figures['forecast_known'] else None], currency, project))
            bucket = kpis.setdefault(currency, dict.fromkeys(('revised', 'variations', 'certified', 'actual',
                                                              'committed', 'forecast'), 0.0))
            for name in bucket:
                bucket[name] += figures[name] if name != 'forecast' or figures['forecast_known'] else 0.0
            if not figures['forecast_known'] and figures['revised']:
                alerts.append({'level': 'warning', 'open': {'model': project._name, 'id': project.id},
                               'text': self.env._(
                    "%s: no approved budget or remaining cost estimate, so no forecast is shown",
                    project.display_name)})
            if figures['budget'] and currency.compare_amounts(figures['forecast'], figures['budget']) > 0:
                alerts.append({'level': 'danger', 'open': {'model': project._name, 'id': project.id},
                               'text': self.env._(
                    "%(project)s: forecast %(forecast)s is over the budget %(budget)s", project=project.display_name,
                    forecast=currency.format(figures['forecast']), budget=currency.format(figures['budget']))})
            if project.nc_progress_gap < -5:
                alerts.append({'level': 'warning', 'open': {'model': project._name, 'id': project.id},
                               'text': self.env._(
                    "%(project)s: %(gap)s points behind the plan", project=project.display_name,
                    gap=round(-project.nc_progress_gap, 1))})
            for custody in self.env['ncollection.construction.custody'].sudo().search(
                    [('project_id', '=', project.id), ('state', '=', 'approved')]).filtered('overdue_days'):
                alerts.append({'level': 'warning', 'open': {'model': custody._name, 'id': custody.id},
                               'text': self.env._(
                    "Custody %(name)s is %(days)s days late", name=custody.name, days=custody.overdue_days)})
        labels = {'revised': self.env._("Contracts, revised"), 'variations': self.env._("Approved variations"),
                  'certified': self.env._("Certified"),
                  'actual': self.env._("Actual cost"), 'committed': self.env._("Committed"),
                  'forecast': self.env._("Forecast at completion")}
        cards = [{'label': labels[name], 'value': value, 'type': M, 'currency': currency.id,
                  'digits': currency.decimal_places,
                  'symbol': currency.name} for currency, bucket in kpis.items() for name, value in bucket.items()]
        return [c(self.env._("Code")), c(self.env._("Project")), c(self.env._("Stage")), c(self.env._("Planned"), P),
                c(self.env._("Actual"), P),
                c(self.env._("Revised contracts"), M),
                c(self.env._("Certified"), M), c(self.env._("Actual cost"), M),
                c(self.env._("Forecast at completion"), M),
                c(self.env._("Forecast margin"), M)], {
                    'rows': rows, 'kpis': cards, 'alerts': alerts}, self.env._(
            "Company currency, at the rate of the cut-off date. Approved documents and posted entries only.")

    def _report_progress(self, projects, options):
        c = self._c
        rows = []
        for project in projects:
            contracts = project.nc_contract_ids.filtered(lambda x: x.direction == 'owner' and x._is_live())
            left = sum(max(i.planned_qty - i.accepted_qty, 0.0) for i in contracts.item_ids)
            rows.append(self._row([project.display_name, project.nc_progress_planned, project.nc_progress_actual,
                                   project.nc_progress_gap,
                                   left, project.date_start or None, project.date or None], None, project))
        return [c(self.env._("Project")), c(self.env._("Planned"), P), c(self.env._("Actual"), P),
                c(self.env._("Gap"), P),
                c(self.env._("Units not accepted yet"), Q),
                c(self.env._("Start"), D), c(self.env._("End"), D)], rows, self.env._(
            "Actual: accepted quantity of each owner item, weighted by its weight, or by its value when it has none. "
            "Planned: the same weights on a straight line between the planned dates. "
            "Progress is today's, whatever the cut-off.")

    def _report_comparison(self, projects, options):
        c, rows = self._c, []
        for project in projects:
            f = self.env['ncollection.construction.cost'].sudo()._summary(project, options['date_to'])
            rows.append(self._row([
                project.display_name, f['revised'], f['budget'], f['actual'], f['revised'] - f['actual'],
                f['actual'] - f['budget'],
                *((f['forecast'], f['forecast_margin'],
                   100.0 * f['forecast_margin'] / f['revised'] if f['revised'] else None)
                  if f['forecast_known'] else (None, None, None))],
                project.company_id.currency_id, project))
        return [c(self.env._("Project")), c(self.env._("Contract value"), M), c(self.env._("Budget"), M),
                c(self.env._("Actual cost"), M),
                c(self.env._("Contract less actual"), M),
                c(self.env._("Actual over budget"), M), c(self.env._("Forecast at completion"), M),
                c(self.env._("Forecast margin"), M),
                c(self.env._("Margin %"),
                  P)], rows, self.env._("Company currency. Contract less actual is not a profit: work may remain.")

    def _report_contracts(self, projects, options):
        c = self._c
        rows = [self._row([x.name, self._direction(x.direction), x.partner_id.display_name, x.project_id.display_name,
                           x.original_amount,
                           x.variation_amount, x.revised_amount, x.certified_amount, x.remaining_amount,
                           x.certified_percent if x.revised_amount else None],
                          x.currency_id, x) for x in self._contracts(projects, options)]
        return [c(self.env._("Contract")), c(self.env._("Type")), c(self.env._("Party")), c(self.env._("Project")),
                c(self.env._("Original"), M),
                c(self.env._("Variations"), M),
                c(self.env._("Revised"), M), c(self.env._("Certified"), M), c(self.env._("Not certified"), M),
                c(self.env._("Certified %"), P)], {
                    'rows': rows,
                    'split': 1}, self.env._("Contract currency. Owner contracts and subcontracts are never netted.")

    def _report_boq(self, projects, options):
        c, rows = self._c, []
        for item in self._contracts(projects, options).item_ids:
            rows.append(self._row([
                item.contract_id.name, item.code, item.name, item.uom_id.name, item.planned_qty, item.measured_qty,
                item.accepted_qty,
                item.certified_qty, item.remaining_qty, item.unit_price, item.current_line_id.amount],
                item.currency_id, item))
        return [c(self.env._("Contract")), c(self.env._("Code")), c(self.env._("Item")), c(self.env._("Unit")),
                c(self.env._("Contract quantity"), Q),
                c(self.env._("Executed"), Q),
                c(self.env._("Accepted"), Q), c(self.env._("Certified"), Q), c(self.env._("Remaining"), Q),
                c(self.env._("Price"), M, sum=False),
                c(self.env._("Value"), M)], rows, self.env._("Quantities of the BOQ in force.")

    def _report_certificates(self, projects, options):
        c, rows = self._c, []
        for contract in self._contracts(projects, {**options, 'status': None}):
            wanted = contract.certificate_ids.filtered(lambda k: k.state == (options['status'] or 'approved'))
            for x in wanted.filtered(lambda k: self._within(k.date, options)).sorted('number'):
                invoice = x.move_id
                sign = -1 if invoice.move_type in ('out_refund', 'in_refund') else 1
                rows.append(self._row([
                    x.name, self._direction(x.direction), x.partner_id.display_name, x.date,
                    x.gross_amount or x.claim_amount,
                    x.net_amount, sign * x.paid_amount,
                    x.net_amount - sign * x.paid_amount if not x.is_opening else 0.0,
                    invoice.name if invoice.state == 'posted' else '', self._state(x)], x.currency_id, x))
        return [c(self.env._("Certificate")), c(self.env._("Type")), c(self.env._("Party")), c(self.env._("Date"), D),
                c(self.env._("Gross"), M), c(self.env._("Net"), M),
                c(self.env._("Paid"), M),
                c(self.env._("Balance"), M), c(self.env._("Invoice")),
                c(self.env._("Status"))], {'rows': rows, 'split': 1}, self.env._(
            "Paid is what Odoo reconciled with the invoice. Receivables and payables are totalled apart. "
            "Opening history has no "
            "balance here: it was invoiced before this system.")

    def _report_parties(self, projects, options):
        """Per owner item, in quantity: the same executed work seen from both sides, never added together."""
        c, rows = self._c, []
        for item in self._contracts(projects, options, 'owner').item_ids:
            shares = item.share_item_ids.filtered(lambda s: s.contract_id._is_live())
            certified = sum(s.uom_id._compute_quantity(s.certified_qty, item.uom_id, round=False) for s in shares)
            given = sum(s.uom_id._compute_quantity(s.planned_qty, item.uom_id, round=False) for s in shares)
            value = item.currency_id
            owner_value = sum(item.env['ncollection.construction.certificate.line'].search([
                ('item_id', '=', item.id), ('certificate_id.state', '=', 'approved')]).mapped('amount'))
            sub_value = sum(x.currency_id._convert(x.amount, value, item.company_id, options['date_to'])
                            for x in item.env['ncollection.construction.certificate.line'].search([
                                ('item_id', 'in', shares.ids), ('certificate_id.state', '=', 'approved')]))
            rows.append(self._row([item.contract_id.name, item.display_name, item.planned_qty, item.accepted_qty,
                                   item.certified_qty,
                                   given, certified, item.certified_qty - certified, owner_value, sub_value], value,
                                  item))
        return [c(self.env._("Contract")), c(self.env._("Item")), c(self.env._("Contract quantity"), Q),
                c(self.env._("Accepted"), Q),
                c(self.env._("Certified by the owner"), Q),
                c(self.env._("Subcontracted"), Q), c(self.env._("Certified to subcontractors"), Q),
                c(self.env._("Difference"), Q),
                c(self.env._("Owner value"), M),
                c(self.env._("Subcontract value"),
                  M)], rows, self.env._("Subcontract values are shown in the owner contract's currency.")

    def _report_subcontracts(self, projects, options):
        c = self._c
        rows = [self._row([x.name, x.partner_id.display_name, x.project_id.display_name, x.revised_amount,
                           x.certified_amount,
                           x.remaining_amount if x.state not in ('completed', 'closed') else 0.0,
                           x.invoiced_amount, x.paid_amount, x.due_amount],
                          x.currency_id, x) for x in self._contracts(projects, options, 'subcontract')]
        return [c(self.env._("Subcontract")), c(self.env._("Subcontractor")), c(self.env._("Project")),
                c(self.env._("Value"), M), c(self.env._("Certified"), M),
                c(self.env._("Commitment left"), M), c(self.env._("Billed"), M), c(self.env._("Paid"), M),
                c(self.env._("Owed"), M)], rows, self.env._(
            "Commitment left is work not certified yet. A payment is not a cost and does not change it.")

    def _report_balances(self, projects, options):
        c, rows = self._c, []
        for x in self._contracts(projects, options):
            certificates = x.certificate_ids.filtered(lambda k: k.state == 'approved')
            held = sum(certificates.mapped('retention_amount')) + sum(certificates.mapped('opening_retention'))
            paid = sum(certificates.filtered(lambda k: k.kind == 'advance').mapped('claim_amount')) \
                + sum(certificates.mapped('opening_advance'))
            rows.append(self._row([x.name, self._direction(x.direction), x.partner_id.display_name, held,
                                   held - x.retention_balance,
                                   x.retention_balance, paid, paid - x.advance_balance, x.advance_balance],
                                  x.currency_id, x))
        return [c(self.env._("Contract")), c(self.env._("Type")), c(self.env._("Party")),
                c(self.env._("Retention kept"), M), c(self.env._("Released"), M),
                c(self.env._("Still held"), M),
                c(self.env._("Advance"), M), c(self.env._("Recovered"), M),
                c(self.env._("To recover"), M)], {'rows': rows, 'split': 1}, self.env._(
            "From approved certificates, in the contract's currency.")

    def _report_advances(self, projects, options):
        """Which certificate gave back which advance, the oldest advance first."""
        c, rows = self._c, []
        for contract in self._contracts(projects, options):
            for row in contract._advance_ledger():
                source, by = row['advance'], row['certificate']
                if self._within(by.date, options):
                    rows.append(self._row([
                        contract.name, self._direction(contract.direction), contract.partner_id.display_name,
                        source.name, source.claim_amount or source.opening_advance, by.name, by.date,
                        row['amount'], row['left']],
                        contract.currency_id, by))
        return [c(self.env._("Contract")), c(self.env._("Type")), c(self.env._("Party")), c(self.env._("Advance")),
                c(self.env._("Advance amount"), M, sum=False), c(self.env._("Recovered by")), c(self.env._("Date"), D),
                c(self.env._("Recovered"), M), c(self.env._("Left after it"), M, sum=False)], {
                    'rows': rows, 'split': 1}, self.env._(
            "Approved certificates only. The oldest advance is recovered first, and a reversed certificate gives back "
            "what it recovered.")

    def _report_overdue(self, projects, options):
        c, rows = self._c, []
        moves = self._seen(projects.nc_contract_ids).certificate_ids.move_id
        if self.env['ncollection.construction.expense'].has_access('read'):     # a price role sees no site cost
            moves |= self.env['ncollection.construction.expense'].sudo().search(
                [('project_id', 'in', projects.ids)]).filtered(lambda e: e.funding == 'vendor').move_id
        for x in moves.filtered(lambda m: m.state == 'posted' and m.invoice_date_due
                                and m.invoice_date_due < options['date_to']
                                and m.amount_residual).sorted('invoice_date_due'):
            if options['partner_ids'] and x.partner_id.id not in options['partner_ids']:
                continue
            owner = x.move_type.startswith('out_')
            sign = -1 if x.move_type.endswith('refund') else 1
            rows.append(self._row([x.name, self.env._("To collect") if owner else self.env._("To pay"),
                                   x.partner_id.display_name,
                                   x.invoice_date_due,
                                   (options['date_to'] - x.invoice_date_due).days, sign * x.amount_residual],
                                  x.currency_id, x))
        return [c(self.env._("Document")), c(self.env._("Type")), c(self.env._("Party")), c(self.env._("Due"), D),
                c(self.env._("Days late"), N),
                c(self.env._("Balance"), M)], {
            'rows': rows,
            'split': 1}, self.env._("Posted invoices and bills of the projects, unpaid after their due date.")

    def _report_procurement(self, projects, options):
        c, rows = self._c, []
        for project in projects:
            for x in self.env['ncollection.construction.material.plan']._rows(project):
                rows.append(self._row([project.display_name, x['item'].display_name or self.env._("Not assigned"),
                                       x['product'].display_name,
                                       x['product'].uom_id.name, x['planned'], x['used'], x['available'], x['ordered'],
                                       x['inbound'],
                                       x['asked'], x['to_request'], x['surplus'], x['shortage']], None,
                                      x['item'] or project))
        return [c(self.env._("Project")), c(self.env._("Work item")), c(self.env._("Material")), c(self.env._("Unit")),
                c(self.env._("Planned"), Q),
                c(self.env._("Used"), Q),
                c(self.env._("Available"), Q), c(self.env._("Ordered"), Q), c(self.env._("On the way"), Q),
                c(self.env._("Requested"), Q),
                c(self.env._("To request"), Q),
                c(self.env._("Surplus"), Q), c(self.env._("Shortage"), Q)], rows, self.env._(
            "Per work item: a surplus on one item never hides a shortage on another. To request is "
            "planned less used, available, on the "
            "way and already requested.")

    def _report_consumption(self, projects, options):
        c, rows = self._c, []
        lines = self.env['ncollection.construction.material.move.line'].sudo().search([
            ('project_id', 'in', projects.ids), ('move_state', '=', 'approved'), ('date', '<=', options['date_to'])],
            order='date, id')
        cost, back = self.env.user.has_group('ncollection_construction.group_cost'), lines._returned_shares()
        for x in lines.filtered(lambda x: self._within(x.date, options)):
            kept = 1.0 - back[x]
            if not kept and x.quantity:
                continue
            rows.append(self._row([x.date, x.move_id.name, self._state(x, 'kind'), x.project_id.display_name,
                                   x.item_id.display_name,
                                   x.product_id.display_name, x.uom_id.name, x.quantity * kept]
                                  + ([x.value * kept] if cost else []),
                                  x.currency_id if cost else None, x.move_id))
        return [c(self.env._("Date"), D), c(self.env._("Document")), c(self.env._("Movement")),
                c(self.env._("Project")), c(self.env._("Work item")),
                c(self.env._("Material")), c(self.env._("Unit")),
                c(self.env._("Quantity"),
                  Q)] + ([c(self.env._("Cost"), M)] if cost
                         else []), rows, self.env._(
            "Only used and wasted material is a cost. What Inventory took back is left out.")

    def _cost_facts(self, projects, options):
        """Actual cost, one row per source document: (project, item, type, amount, date, record), company currency."""
        facts = []
        for x in self.env['ncollection.construction.expense.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('state', '=', 'approved')]):
            expense = x.expense_id
            if expense.funding == 'vendor' and expense.move_id.state != 'posted':
                continue
            if self._within(expense.date, options):
                facts.append((x.project_id, x.item_id, x.kind, x._untaxed(), expense.date, expense))
        used = self.env['ncollection.construction.material.move.line'].sudo().search([
            ('project_id', 'in', projects.ids), ('move_state', '=', 'approved'), ('kind', 'in', ('consume', 'waste'))])
        for x, back in used._returned_shares().items():
            if self._within(x.date, options):
                facts.append((x.project_id, x.item_id, 'material', x.value * (1.0 - back), x.date, x.move_id))
        for x in self.env['ncollection.construction.allocation.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('state', '=', 'approved')]):
            if self._within(x.date, options):
                facts.append((x.project_id, x.item_id, x.kind, x.amount, x.date, x.allocation_id))
        for x in self.env['ncollection.construction.certificate.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('direction', '=', 'subcontract'),
                ('certificate_id.state', '=', 'approved')]):
            bill = x.certificate_id.move_id
            if bill.state == 'posted' and self._within(bill.date, options):
                facts.append((x.project_id, x.item_id.source_item_id, 'subcontract', x.currency_id._convert(
                    x.contract_id._net_of_tax(x.amount), x.company_id.currency_id, x.company_id, bill.date),
                    bill.date, x.certificate_id))
        return facts

    def _report_costs(self, projects, options):
        c, rows, table = self._c, [], {}
        field = self.env['ncollection.construction.expense.line']._fields['kind']
        kinds = dict(field._description_selection(self.env))
        for project, item, kind, amount, _day, _record in self._cost_facts(projects, options):
            table.setdefault((project, item, kind), [0.0, 0.0])[1] += amount
        for x in self.env['ncollection.construction.budget.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('budget_id.in_force', '=', True)]):
            table.setdefault((x.project_id, x.item_id, x.kind), [0.0, 0.0])[0] += x.amount
        for project in projects:        # the ledger decides the total; what no document explains is its own row
            posted = 0.0
            if project.account_id:
                domain = self.env['ncollection.construction.cost']._analytic_domain(
                    project, options['date_to'], options['date_from'])
                posted = -sum(self.env['account.analytic.line'].sudo().search(domain).mapped('amount'))
            known = sum(actual for (p, _item, _kind), (_budget, actual) in table.items() if p == project)
            if not project.company_id.currency_id.is_zero(posted - known):
                table.setdefault((project, self.env['ncollection.construction.boq.item'].sudo(), None),
                                 [0.0, 0.0])[1] += posted - known
        for (project, item, kind), (budget, actual) in sorted(
                table.items(), key=lambda t: (t[0][0].id, t[0][1].code or '~', t[0][2] or '~')):
            rows.append(self._row([project.display_name, item.display_name if item else self.env._("Not assigned"),
                                   kinds.get(kind) or self.env._("Other posted entries"), budget, actual,
                                   actual - budget],
                                  project.company_id.currency_id, item or project))
        return [c(self.env._("Project")), c(self.env._("Work item")), c(self.env._("Cost type")),
                c(self.env._("Budget"), M), c(self.env._("Actual"), M),
                c(self.env._("Over budget"), M)], rows, self.env._(
            "Company currency. The total equals the posted cost of the project's cost centre.")

    def _report_cost_lines(self, projects, options):
        c = self._c
        field = self.env['ncollection.construction.expense.line']._fields['kind']
        kinds = dict(field._description_selection(self.env))
        hidden = projects.nc_contract_ids - self._seen(projects.nc_contract_ids)
        rows = [self._row([day, record.display_name, project.display_name, item.display_name if item else '',
                           kinds.get(kind, ''), amount],
                          project.company_id.currency_id, record)
                for project, item, kind, amount, day,
                record in sorted(self._cost_facts(projects, options), key=lambda f: (f[4], f[5].id))
                if 'contract_id' not in record._fields or record.contract_id not in hidden]
        return [c(self.env._("Date"), D), c(self.env._("Document")), c(self.env._("Project")),
                c(self.env._("Work item")), c(self.env._("Cost type")),
                c(self.env._("Amount"), M)], rows, self.env._(
            "Every Construction document that put a cost in the books.")

    def _report_forecast(self, projects, options):
        c, rows = self._c, []
        for project in projects:
            f = self.env['ncollection.construction.cost'].sudo()._summary(project, options['date_to'])
            rows.append(self._row([project.display_name, f['budget'], f['actual'], f['committed'], f['estimate'],
                                   f['forecast'] if f['forecast_known'] else None,
                                   f['budget'] - f['forecast'] if f['budget'] else None, f['effort_estimate']],
                                  project.company_id.currency_id, project))
        return [c(self.env._("Project")), c(self.env._("Budget"), M), c(self.env._("Actual"), M),
                c(self.env._("Committed"), M),
                c(self.env._("Estimate of the rest"), M),
                c(self.env._("Forecast at completion"), M), c(self.env._("Budget left"), M),
                c(self.env._("Timesheet estimate (not a cost)"), M)], rows, self.env._(
            "Forecast is actual, plus committed, plus the approved estimate of what is not committed. Without "
            "that estimate it is the "
            "budget, or what is spent and committed when that is more. Timesheets are never added.")

    def _report_cashflow(self, projects, options):
        """Money that moved: payments reconciled with the projects' invoices, bills and custodies."""
        c, rows = self._c, []
        for project in projects:
            currency, received, paid = project.company_id.currency_id, 0.0, 0.0
            expenses = self.env['ncollection.construction.expense'].sudo().search([
                ('project_id', '=', project.id), ('funding', '=', 'vendor')])
            certificates = project.nc_contract_ids.certificate_ids
            for direction, moves in (('in', certificates.filtered(lambda k: k.direction == 'owner').move_id),
                                     ('out', certificates.filtered(lambda k: k.direction == 'subcontract').move_id
                                      | expenses.move_id)):
                lines = moves.filtered(lambda m: m.state == 'posted').line_ids.filtered(
                    lambda x: x.account_id.account_type in ('asset_receivable', 'liability_payable'))
                for part in lines.matched_debit_ids | lines.matched_credit_ids:
                    other = (part.debit_move_id | part.credit_move_id) - lines
                    if not other or not (other.payment_id or other.move_id.statement_line_id
                                         or other.move_id.origin_payment_id):
                        continue
                    if not self._within(other.date, options):
                        continue
                    mine = part.debit_move_id if part.debit_move_id in lines else part.credit_move_id
                    # the money at the payment's own rate; the exchange difference is not cash
                    side = 'credit' if mine == part.debit_move_id else 'debit'
                    cash = part['%s_amount_currency' % side] * abs(other.balance / other.amount_currency) \
                        if other.amount_currency else part.amount
                    if direction == 'in':
                        received += cash if mine.balance > 0 else -cash
                    else:
                        paid += cash if mine.balance < 0 else -cash
            custodies = self.env['ncollection.construction.custody'].sudo().search([('project_id', '=', project.id)])
            for payment in custodies.payment_ids:
                if payment.state in ('in_process', 'paid') and self._within(payment.date, options):
                    paid -= payment.amount_company_currency_signed
            rows.append(self._row([project.display_name, received, paid, received - paid], currency, project))
        return [c(self.env._("Project")), c(self.env._("Received"), M), c(self.env._("Paid"), M),
                c(self.env._("Net cash"), M)], rows, self.env._(
            "Company currency, on the payment date. An unpaid invoice is not cash. Cash given to a custody counts "
            "when it is paid out, so its "
            "expenses are not counted again. Payments made outside Construction documents are not here.")

    def _report_variations(self, projects, options):
        c = self._c
        variations = self._seen(projects.nc_contract_ids).variation_ids.filtered(
            lambda v: v.state == (options['status'] or 'approved') and self._within(v.date, options))
        rows = [self._row([x.name, x.title, x.contract_id.name, x.date, x.amount_delta, x.extension_days,
                           self._state(x)],
                          x.currency_id, x) for x in variations]
        return [c(self.env._("Variation")), c(self.env._("Subject")), c(self.env._("Contract")),
                c(self.env._("Date"), D), c(self.env._("Effect on value"), M),
                c(self.env._("Days added"), N),
                c(self.env._("Status"))], rows, self.env._(
            "Approved variations only, unless another status is chosen.")

    def _report_quality(self, projects, options):
        c, rows = self._c, []
        for project in projects:
            decided = self.env['ncollection.construction.inspection'].sudo().search([
                ('project_id', '=', project.id), ('state', 'in', ('passed', 'failed'))]).filtered(
                    lambda i: self._within(i.date, options))
            passed = len(decided.filtered(lambda i: i.state == 'passed'))
            reports = self.env['ncollection.construction.ncr'].sudo().search([('project_id', '=', project.id)])
            is_open = reports.filtered(lambda r: r.state != 'closed')
            late = is_open.filtered(lambda r: r.due_date and r.due_date < options['date_to'])
            rows.append(self._row([project.display_name, len(decided), passed, len(decided) - passed,
                                   100.0 * passed / len(decided) if decided else None, len(reports), len(is_open),
                                   len(late)], None, project))
        return [c(self.env._("Project")), c(self.env._("Decisions"), N), c(self.env._("Passed"), N),
                c(self.env._("Failed"), N), c(self.env._("Accepted %"), P),
                c(self.env._("Non-conformances"), N), c(self.env._("Open"), N),
                c(self.env._("Late"), N)], rows, self.env._(
            "Accepted % is passed over all decisions, re-inspections included.")

    def _report_profitability(self, projects, options):
        c, rows = self._c, []
        for project in projects:
            f = self.env['ncollection.construction.cost'].sudo()._summary(project, options['date_to'])
            rows.append(self._row([project.display_name, f['revised'], f['revenue'], f['actual'], f['profit'],
                                   100.0 * f['profit'] / f['revenue'] if f['revenue'] else None,
                                   f['forecast_margin'] if f['forecast_known'] else None],
                                  project.company_id.currency_id, project))
        return [c(self.env._("Project")), c(self.env._("Contract value"), M), c(self.env._("Recognised revenue"), M),
                c(self.env._("Actual cost"), M),
                c(self.env._("Profit to date"), M), c(self.env._("Profit %"), P),
                c(self.env._("Margin at completion"), M)], rows, self.env._(
            "Recognised revenue is what is posted on income accounts of the project's cost centre, "
            "by the approved policy.")

    def _report_custodies(self, projects, options):
        c = self._c
        custodies = self.env['ncollection.construction.custody'].sudo().search([
            ('project_id', 'in', projects.ids), ('state', '=', options['status']) if options['status']
            else ('state', 'in', ('approved', 'closed')), ('date', '<=', options['date_to'])], order='date, id')
        rows = [self._row([x.name, x.partner_id.display_name, self._state(x, 'holder_type'), x.site or '',
                           x.project_id.display_name, x.date,
                           x.disbursed_amount, x.spent_amount, x.returned_amount, x.balance, x.overdue_days],
                          x.currency_id, x)
                for x in custodies if not options['partner_ids'] or x.partner_id.id in options['partner_ids']]
        return [c(self.env._("Custody")), c(self.env._("Holder")), c(self.env._("Holder type")), c(self.env._("Site")),
                c(self.env._("Project")), c(self.env._("Date"), D),
                c(self.env._("Paid out"), M),
                c(self.env._("Settled"), M), c(self.env._("Returned"), M), c(self.env._("Still held"), M),
                c(self.env._("Days late"), N)], rows, self.env._(
            "Money still held is cash, not a cost. Only the settled part is a cost.")

    def _report_payments(self, projects, options):
        c, hidden = self._c, projects.nc_contract_ids - self._seen(projects.nc_contract_ids)
        requests = self.env['ncollection.construction.payment.request'].sudo().search([
            ('project_id', 'in', projects.ids), ('contract_id', 'not in', hidden.ids),
            ('state', '=', options['status']) if options['status'] else
            ('state', 'in', ('submitted', 'approved'))], order='date, id')
        rows = [self._row([x.name, self._state(x, 'kind'), x.partner_id.display_name, x.project_id.display_name,
                           x.date, x.amount, x.paid_amount,
                           x.amount - x.paid_amount, self._state(x), x.next_approval or ''], x.currency_id, x)
                for x in requests if self._within(x.date, options)
                and (not options['partner_ids'] or x.partner_id.id in options['partner_ids'])]
        return [c(self.env._("Request")), c(self.env._("Type")), c(self.env._("Pay to")), c(self.env._("Project")),
                c(self.env._("Date"), D), c(self.env._("Amount"), M),
                c(self.env._("Paid"), M),
                c(self.env._("Left"), M), c(self.env._("Status")),
                c(self.env._("Waiting for"))], rows, self.env._(
            "Requests in review and approved, unless another status is chosen.")
