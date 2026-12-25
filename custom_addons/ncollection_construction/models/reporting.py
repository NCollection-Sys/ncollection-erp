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
        _ = self.env._
        price, cost, reader = 'group_price', 'group_cost', 'group_reader'
        return {
            'overview': (_("Portfolio overview"), 'group_cost'), 'progress': (_("Progress"), reader),
            'comparison': (_("Project comparison"), cost), 'contracts': (_("Contract summary"), price),
            'boq': (_("BOQ and quantities"), price), 'certificates': (_("Certified and paid"), price),
            'parties': (_("Owner against subcontractors"), price), 'subcontracts': (_("Subcontract commitments"), price),
            'balances': (_("Retention and advances"), price), 'overdue': (_("Overdue payments"), price),
            'procurement': (_("Material plan and purchasing"), reader), 'consumption': (_("Material movements"), reader),
            'costs': (_("Cost centre: budget against actual"), cost), 'cost_lines': (_("Cost documents"), cost),
            'forecast': (_("Commitments and forecast at completion"), cost), 'cashflow': (_("Cash flow"), cost),
            'variations': (_("Variations"), price), 'quality': (_("Quality"), reader),
            'profitability': (_("Profitability"), cost), 'custodies': (_("Custodies"), cost),
            'payments': (_("Payment requests"), cost)}

    @api.model
    def _allowed(self, kind):
        entry = self._catalogue().get(kind)
        if not entry:
            raise UserError(self.env._("Unknown report."))
        user = self.env.user
        return user.has_group('ncollection_construction.group_reader') and user.has_group('ncollection_construction.%s' % entry[1])

    @api.model
    def catalogue(self):
        """The reports this user may open."""
        return [{'kind': kind, 'label': label} for kind, (label, _group) in self._catalogue().items() if self._allowed(kind)]

    @api.model
    def options(self):
        """What the filters may offer: the user's own projects and the parties of those projects."""
        projects = self._projects({})
        parties = projects.sudo().nc_contract_ids.partner_id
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
                'status': status if status in ('draft', 'submitted', 'approved', 'closed', 'rejected', 'cancelled') else None}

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
        self.env['ncollection.construction.contract'].check_access('read')      # the plan too: figures are read by the server
        options = self._clean(filters)
        projects = self._projects(options).sudo()
        columns, rows, text = getattr(self, '_report_%s' % kind)(projects, options)
        extra = {}
        if isinstance(rows, dict):
            extra, rows = {k: v for k, v in rows.items() if k != 'rows'}, rows['rows']
        totals = {}
        for row in rows:
            bucket = totals.setdefault(row.get('currency'), [0.0] * len(columns))
            for index, column in enumerate(columns):
                if column['type'] == M and column.get('sum', True):
                    bucket[index] += row['cells'][index] or 0.0
        summed = any(c['type'] == M and c.get('sum', True) for c in columns)
        currencies = {c.id: {'name': c.name, 'digits': c.decimal_places, 'symbol': c.symbol} for c in self.env[
            'res.currency'].with_context(active_test=False).browse({r['currency'] for r in rows if r.get('currency')})}
        return {'kind': kind, 'title': self._catalogue()[kind][0], 'help': text, 'columns': columns, 'rows': rows,
                'totals': [{'currency': currency, 'cells': [
                    cells[i] if c['type'] == M and c.get('sum', True) else None for i, c in enumerate(columns)]}
                    for currency, cells in totals.items()] if summed and rows else [],
                'currencies': currencies, 'date_from': str(options['date_from'] or ''), 'date_to': str(options['date_to']),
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

    def _contracts(self, projects, options, direction=None):
        contracts = projects.nc_contract_ids.filtered(lambda c: c.state == options['status'] if options['status'] else c._is_live())
        if direction:
            contracts = contracts.filtered(lambda c: c.direction == direction)
        if options['partner_ids']:
            contracts = contracts.filtered(lambda c: c.partner_id.id in options['partner_ids'])
        return contracts

    def _within(self, day, options):
        return bool(day) and day <= options['date_to'] and (not options['date_from'] or day >= options['date_from'])

    def _direction(self, value):
        return dict(self.env['ncollection.construction.contract']._fields['direction']._description_selection(self.env))[value]

    def _state(self, record, name='state'):
        return dict(record._fields[name]._description_selection(self.env)).get(record[name], '')

    # ------------------------------------------------------------------ reports
    def _report_overview(self, projects, options):
        _, c, rows, kpis, alerts, Cost = self.env._, self._c, [], {}, [], self.env['ncollection.construction.cost'].sudo()
        for project in projects:
            figures, currency = Cost._summary(project, options['date_to']), project.company_id.currency_id
            rows.append(self._row([
                project.nc_code, project.name, dict(project._fields['nc_stage']._description_selection(self.env))[project.nc_stage],
                project.nc_progress_planned, project.nc_progress_actual, figures['revised'], figures['certified'],
                figures['actual'], figures['forecast'] if figures['forecast_known'] else None,
                figures['forecast_margin'] if figures['forecast_known'] else None], currency, project))
            bucket = kpis.setdefault(currency, dict.fromkeys(('revised', 'variations', 'certified', 'actual', 'committed', 'forecast'), 0.0))
            for name in bucket:
                bucket[name] += figures[name] if name != 'forecast' or figures['forecast_known'] else 0.0
            if not figures['forecast_known'] and figures['revised']:
                alerts.append({'level': 'warning', 'open': {'model': project._name, 'id': project.id}, 'text': _(
                    "%s: no approved budget or remaining cost estimate, so no forecast is shown", project.display_name)})
            if figures['budget'] and currency.compare_amounts(figures['forecast'], figures['budget']) > 0:
                alerts.append({'level': 'danger', 'open': {'model': project._name, 'id': project.id}, 'text': _(
                    "%(project)s: forecast %(forecast)s is over the budget %(budget)s", project=project.display_name,
                    forecast=currency.format(figures['forecast']), budget=currency.format(figures['budget']))})
            if project.nc_progress_gap < -5:
                alerts.append({'level': 'warning', 'open': {'model': project._name, 'id': project.id}, 'text': _(
                    "%(project)s: %(gap)s points behind the plan", project=project.display_name, gap=round(-project.nc_progress_gap, 1))})
            for custody in self.env['ncollection.construction.custody'].sudo().search(
                    [('project_id', '=', project.id), ('state', '=', 'approved')]).filtered('overdue_days'):
                alerts.append({'level': 'warning', 'open': {'model': custody._name, 'id': custody.id}, 'text': _(
                    "Custody %(name)s is %(days)s days late", name=custody.name, days=custody.overdue_days)})
        labels = {'revised': _("Contracts, revised"), 'variations': _("Approved variations"), 'certified': _("Certified"),
                  'actual': _("Actual cost"), 'committed': _("Committed"), 'forecast': _("Forecast at completion")}
        cards = [{'label': labels[name], 'value': value, 'type': M, 'currency': currency.id, 'digits': currency.decimal_places,
                  'symbol': currency.name} for currency, bucket in kpis.items() for name, value in bucket.items()]
        return [c(_("Code")), c(_("Project")), c(_("Stage")), c(_("Planned"), P), c(_("Actual"), P), c(_("Revised contracts"), M),
                c(_("Certified"), M), c(_("Actual cost"), M), c(_("Forecast at completion"), M), c(_("Forecast margin"), M)], {
                    'rows': rows, 'kpis': cards, 'alerts': alerts}, _(
            "Company currency, at the rate of the cut-off date. Approved documents and posted entries only.")

    def _report_progress(self, projects, options):
        _, c = self.env._, self._c
        rows = []
        for project in projects:
            contracts = project.nc_contract_ids.filtered(lambda x: x.direction == 'owner' and x._is_live())
            left = sum(max(i.planned_qty - i.accepted_qty, 0.0) for i in contracts.item_ids)
            rows.append(self._row([project.display_name, project.nc_progress_planned, project.nc_progress_actual, project.nc_progress_gap,
                                   left, project.date_start or None, project.date or None], None, project))
        return [c(_("Project")), c(_("Planned"), P), c(_("Actual"), P), c(_("Gap"), P), c(_("Units not accepted yet"), Q),
                c(_("Start"), D), c(_("End"), D)], rows, _(
            "Actual: accepted quantity of each owner item, weighted by its weight, or by its value when it has none. "
            "Planned: the same weights on a straight line between the planned dates. Progress is today's, whatever the cut-off.")

    def _report_comparison(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for project in projects:
            f = self.env['ncollection.construction.cost'].sudo()._summary(project, options['date_to'])
            rows.append(self._row([
                project.display_name, f['revised'], f['budget'], f['actual'], f['revised'] - f['actual'], f['actual'] - f['budget'],
                *((f['forecast'], f['forecast_margin'], 100.0 * f['forecast_margin'] / f['revised'] if f['revised'] else 0.0)
                  if f['forecast_known'] else (None, None, None))],
                project.company_id.currency_id, project))
        return [c(_("Project")), c(_("Contract value"), M), c(_("Budget"), M), c(_("Actual cost"), M), c(_("Contract less actual"), M),
                c(_("Actual over budget"), M), c(_("Forecast at completion"), M), c(_("Forecast margin"), M),
                c(_("Margin %"), P)], rows, _("Company currency. Contract less actual is not a profit: work may remain.")

    def _report_contracts(self, projects, options):
        _, c = self.env._, self._c
        rows = [self._row([x.name, self._direction(x.direction), x.partner_id.display_name, x.project_id.display_name, x.original_amount,
                           x.variation_amount, x.revised_amount, x.certified_amount, x.remaining_amount, x.certified_percent],
                          x.currency_id, x) for x in self._contracts(projects, options)]
        return [c(_("Contract")), c(_("Type")), c(_("Party")), c(_("Project")), c(_("Original"), M), c(_("Variations"), M),
                c(_("Revised"), M), c(_("Certified"), M), c(_("Not certified"), M), c(_("Certified %"), P)], {
                    'rows': rows, 'no_mix': True}, _("Contract currency. Owner contracts and subcontracts are never netted.")

    def _report_boq(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for item in self._contracts(projects, options).item_ids:
            rows.append(self._row([
                item.contract_id.name, item.code, item.name, item.uom_id.name, item.planned_qty, item.measured_qty, item.accepted_qty,
                item.certified_qty, item.remaining_qty, item.unit_price, item.current_line_id.amount], item.currency_id, item))
        return [c(_("Contract")), c(_("Code")), c(_("Item")), c(_("Unit")), c(_("Contract quantity"), Q), c(_("Executed"), Q),
                c(_("Accepted"), Q), c(_("Certified"), Q), c(_("Remaining"), Q), c(_("Price"), M, sum=False),
                c(_("Value"), M)], rows, _("Quantities of the BOQ in force.")

    def _report_certificates(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for contract in self._contracts(projects, {**options, 'status': None}):
            for x in contract.certificate_ids.filtered(
                    lambda k: k.state == (options['status'] or 'approved') and self._within(k.date, options)).sorted('number'):
                invoice = x.move_id
                sign = -1 if invoice.move_type in ('out_refund', 'in_refund') else 1
                rows.append(self._row([
                    x.name, self._direction(x.direction), x.partner_id.display_name, x.date, x.gross_amount or x.claim_amount,
                    x.net_amount, sign * x.paid_amount, x.net_amount - sign * x.paid_amount if not x.is_opening else 0.0,
                    invoice.name if invoice.state == 'posted' else '', self._state(x)], x.currency_id, x))
        return [c(_("Certificate")), c(_("Type")), c(_("Party")), c(_("Date"), D), c(_("Gross"), M), c(_("Net"), M), c(_("Paid"), M),
                c(_("Balance"), M), c(_("Invoice")), c(_("Status"))], {'rows': rows, 'split': 1}, _(
            "Paid is what Odoo reconciled with the invoice. Receivables and payables are totalled apart. Opening history has no "
            "balance here: it was invoiced before this system.")

    def _report_parties(self, projects, options):
        """Per owner item, in quantity: the same executed work seen from both sides, never added together."""
        _, c, rows = self.env._, self._c, []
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
            rows.append(self._row([item.contract_id.name, item.display_name, item.planned_qty, item.accepted_qty, item.certified_qty,
                                   given, certified, item.certified_qty - certified, owner_value, sub_value], value, item))
        return [c(_("Contract")), c(_("Item")), c(_("Contract quantity"), Q), c(_("Accepted"), Q), c(_("Certified by the owner"), Q),
                c(_("Subcontracted"), Q), c(_("Certified to subcontractors"), Q), c(_("Difference"), Q), c(_("Owner value"), M),
                c(_("Subcontract value"), M)], rows, _("Subcontract values are shown in the owner contract's currency.")

    def _report_subcontracts(self, projects, options):
        _, c = self.env._, self._c
        rows = [self._row([x.name, x.partner_id.display_name, x.project_id.display_name, x.revised_amount, x.certified_amount,
                           x.remaining_amount if x.state != 'closed' else 0.0, x.invoiced_amount, x.paid_amount, x.due_amount],
                          x.currency_id, x) for x in self._contracts(projects, options, 'subcontract')]
        return [c(_("Subcontract")), c(_("Subcontractor")), c(_("Project")), c(_("Value"), M), c(_("Certified"), M),
                c(_("Commitment left"), M), c(_("Billed"), M), c(_("Paid"), M), c(_("Owed"), M)], rows, _(
            "Commitment left is work not certified yet. A payment is not a cost and does not change it.")

    def _report_balances(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for x in self._contracts(projects, options):
            certificates = x.certificate_ids.filtered(lambda k: k.state == 'approved')
            held, paid = sum(certificates.mapped('retention_amount')), sum(
                certificates.filtered(lambda k: k.kind == 'advance').mapped('claim_amount'))
            rows.append(self._row([x.name, self._direction(x.direction), x.partner_id.display_name, held, held - x.retention_balance,
                                   x.retention_balance, paid, paid - x.advance_balance, x.advance_balance], x.currency_id, x))
        return [c(_("Contract")), c(_("Type")), c(_("Party")), c(_("Retention kept"), M), c(_("Released"), M), c(_("Still held"), M),
                c(_("Advance"), M), c(_("Recovered"), M), c(_("To recover"), M)], {'rows': rows, 'split': 1}, _(
            "From approved certificates, in the contract's currency.")

    def _report_overdue(self, projects, options):
        _, c, rows = self.env._, self._c, []
        moves = projects.nc_contract_ids.certificate_ids.move_id | self.env['ncollection.construction.expense'].sudo().search(
            [('project_id', 'in', projects.ids)]).filtered(lambda e: e.funding == 'vendor').move_id
        for x in moves.filtered(lambda m: m.state == 'posted' and m.invoice_date_due and m.invoice_date_due < options['date_to']
                                and m.amount_residual).sorted('invoice_date_due'):
            if options['partner_ids'] and x.partner_id.id not in options['partner_ids']:
                continue
            owner = x.move_type.startswith('out_')
            sign = -1 if x.move_type.endswith('refund') else 1
            rows.append(self._row([x.name, _("To collect") if owner else _("To pay"), x.partner_id.display_name, x.invoice_date_due,
                                   (options['date_to'] - x.invoice_date_due).days, sign * x.amount_residual], x.currency_id, x))
        return [c(_("Document")), c(_("Type")), c(_("Party")), c(_("Due"), D), c(_("Days late"), N), c(_("Balance"), M)], {
            'rows': rows, 'split': 1}, _("Posted invoices and bills of the projects, unpaid after their due date.")

    def _report_procurement(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for project in projects:
            for x in self.env['ncollection.construction.material.plan']._rows(project):
                rows.append(self._row([project.display_name, x['item'].display_name or _("Not assigned"), x['product'].display_name,
                                       x['product'].uom_id.name, x['planned'], x['used'], x['available'], x['ordered'], x['inbound'],
                                       x['asked'], x['to_request'], x['surplus'], x['shortage']], None, x['item'] or project))
        return [c(_("Project")), c(_("Work item")), c(_("Material")), c(_("Unit")), c(_("Planned"), Q), c(_("Used"), Q),
                c(_("Available"), Q), c(_("Ordered"), Q), c(_("On the way"), Q), c(_("Requested"), Q), c(_("To request"), Q),
                c(_("Surplus"), Q), c(_("Shortage"), Q)], rows, _(
            "Per work item: a surplus on one item never hides a shortage on another. To request is planned less used, available, on the "
            "way and already requested.")

    def _report_consumption(self, projects, options):
        _, c, rows = self.env._, self._c, []
        lines = self.env['ncollection.construction.material.move.line'].sudo().search([
            ('project_id', 'in', projects.ids), ('move_state', '=', 'approved'), ('date', '<=', options['date_to'])], order='date, id')
        cost = self.env.user.has_group('ncollection_construction.group_cost')
        for x in lines.filtered(lambda x: self._within(x.date, options)):
            rows.append(self._row([x.date, x.move_id.name, self._state(x, 'kind'), x.project_id.display_name, x.item_id.display_name,
                                   x.product_id.display_name, x.uom_id.name, x.quantity] + ([x.value] if cost else []),
                                  x.currency_id if cost else None, x.move_id))
        return [c(_("Date"), D), c(_("Document")), c(_("Movement")), c(_("Project")), c(_("Work item")), c(_("Material")), c(_("Unit")),
                c(_("Quantity"), Q)] + ([c(_("Cost"), M)] if cost else []), rows, _("Only used and wasted material is a cost.")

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
        for x in self.env['ncollection.construction.material.move.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('move_state', '=', 'approved'), ('kind', 'in', ('consume', 'waste'))]):
            if self._within(x.date, options):
                facts.append((x.project_id, x.item_id, 'material', x.value, x.date, x.move_id))
        for x in self.env['ncollection.construction.allocation.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('state', '=', 'approved')]):
            if self._within(x.date, options):
                facts.append((x.project_id, x.item_id, x.kind, x.amount, x.date, x.allocation_id))
        for x in self.env['ncollection.construction.certificate.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('direction', '=', 'subcontract'), ('certificate_id.state', '=', 'approved')]):
            bill = x.certificate_id.move_id
            if bill.state == 'posted' and self._within(bill.date, options):
                facts.append((x.project_id, x.item_id.source_item_id, 'subcontract', x.currency_id._convert(
                    x.amount, x.company_id.currency_id, x.company_id, bill.date), bill.date, x.certificate_id))
        return facts

    def _report_costs(self, projects, options):
        _, c, rows, table = self.env._, self._c, [], {}
        kinds = dict(self.env['ncollection.construction.expense.line']._fields['kind']._description_selection(self.env))
        for project, item, kind, amount, _day, _record in self._cost_facts(projects, options):
            table.setdefault((project, item, kind), [0.0, 0.0])[1] += amount
        for x in self.env['ncollection.construction.budget.line'].sudo().search([
                ('project_id', 'in', projects.ids), ('budget_id.in_force', '=', True)]):
            table.setdefault((x.project_id, x.item_id, x.kind), [0.0, 0.0])[0] += x.amount
        for project in projects:        # the ledger decides the total; what no document explains is its own row
            posted = -sum(self.env['account.analytic.line'].sudo().search(self.env['ncollection.construction.cost']._analytic_domain(
                project, options['date_to'], options['date_from'])).mapped('amount')) if project.account_id else 0.0
            known = sum(actual for (p, _item, _kind), (_budget, actual) in table.items() if p == project)
            if not project.company_id.currency_id.is_zero(posted - known):
                table.setdefault((project, self.env['ncollection.construction.boq.item'].sudo(), None), [0.0, 0.0])[1] += posted - known
        for (project, item, kind), (budget, actual) in sorted(
                table.items(), key=lambda t: (t[0][0].id, t[0][1].code or '~', t[0][2] or '~')):
            rows.append(self._row([project.display_name, item.display_name if item else _("Not assigned"),
                                   kinds.get(kind) or _("Other posted entries"), budget, actual, actual - budget],
                                  project.company_id.currency_id, item or project))
        return [c(_("Project")), c(_("Work item")), c(_("Cost type")), c(_("Budget"), M), c(_("Actual"), M), c(_("Over budget"), M)], rows, _(
            "Company currency. The total equals the posted cost of the project's cost centre.")

    def _report_cost_lines(self, projects, options):
        _, c = self.env._, self._c
        kinds = dict(self.env['ncollection.construction.expense.line']._fields['kind']._description_selection(self.env))
        rows = [self._row([day, record.display_name, project.display_name, item.display_name if item else '', kinds.get(kind, ''), amount],
                          project.company_id.currency_id, record)
                for project, item, kind, amount, day, record in sorted(self._cost_facts(projects, options), key=lambda f: (f[4], f[5].id))]
        return [c(_("Date"), D), c(_("Document")), c(_("Project")), c(_("Work item")), c(_("Cost type")), c(_("Amount"), M)], rows, _(
            "Every Construction document that put a cost in the books.")

    def _report_forecast(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for project in projects:
            f = self.env['ncollection.construction.cost'].sudo()._summary(project, options['date_to'])
            rows.append(self._row([project.display_name, f['budget'], f['actual'], f['committed'], f['estimate'],
                                   f['forecast'] if f['forecast_known'] else None,
                                   f['budget'] - f['forecast'] if f['budget'] else None, f['effort_estimate']], project.company_id.currency_id, project))
        return [c(_("Project")), c(_("Budget"), M), c(_("Actual"), M), c(_("Committed"), M), c(_("Estimate of the rest"), M),
                c(_("Forecast at completion"), M), c(_("Budget left"), M), c(_("Timesheet estimate (not a cost)"), M)], rows, _(
            "Forecast is actual, plus committed, plus the approved estimate of what is not committed. Without that estimate it is the "
            "budget, or what is spent and committed when that is more. Timesheets are never added.")

    def _report_cashflow(self, projects, options):
        """Money that moved: payments reconciled with the projects' invoices, bills and custodies."""
        _, c, rows = self.env._, self._c, []
        for project in projects:
            currency, received, paid = project.company_id.currency_id, 0.0, 0.0
            expenses = self.env['ncollection.construction.expense'].sudo().search([('project_id', '=', project.id), ('funding', '=', 'vendor')])
            certificates = project.nc_contract_ids.certificate_ids
            for direction, moves in (('in', certificates.filtered(lambda k: k.direction == 'owner').move_id),
                                     ('out', certificates.filtered(lambda k: k.direction == 'subcontract').move_id | expenses.move_id)):
                lines = moves.filtered(lambda m: m.state == 'posted').line_ids.filtered(
                    lambda x: x.account_id.account_type in ('asset_receivable', 'liability_payable'))
                for part in lines.matched_debit_ids | lines.matched_credit_ids:
                    other = (part.debit_move_id | part.credit_move_id) - lines
                    if not other or not (other.payment_id or other.move_id.statement_line_id or other.move_id.origin_payment_id):
                        continue
                    if not self._within(other.date, options):
                        continue
                    mine = part.debit_move_id if part.debit_move_id in lines else part.credit_move_id
                    if direction == 'in':
                        received += part.amount if mine.balance > 0 else -part.amount
                    else:
                        paid += part.amount if mine.balance < 0 else -part.amount
            for payment in self.env['ncollection.construction.custody'].sudo().search([('project_id', '=', project.id)]).payment_ids:
                if payment.state in ('in_process', 'paid') and self._within(payment.date, options):
                    paid -= payment.amount_company_currency_signed
            rows.append(self._row([project.display_name, received, paid, received - paid], currency, project))
        return [c(_("Project")), c(_("Received"), M), c(_("Paid"), M), c(_("Net cash"), M)], rows, _(
            "Company currency, on the payment date. An unpaid invoice is not cash. Cash given to a custody counts when it is paid out, so its "
            "expenses are not counted again. Payments made outside Construction documents are not here.")

    def _report_variations(self, projects, options):
        _, c = self.env._, self._c
        variations = projects.nc_contract_ids.variation_ids.filtered(
            lambda v: v.state == (options['status'] or 'approved') and self._within(v.date, options))
        rows = [self._row([x.name, x.title, x.contract_id.name, x.date, x.amount_delta, x.extension_days, self._state(x)],
                          x.currency_id, x) for x in variations]
        return [c(_("Variation")), c(_("Subject")), c(_("Contract")), c(_("Date"), D), c(_("Effect on value"), M), c(_("Days added"), N),
                c(_("Status"))], rows, _("Approved variations only, unless another status is chosen.")

    def _report_quality(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for project in projects:
            decided = self.env['ncollection.construction.inspection'].sudo().search([
                ('project_id', '=', project.id), ('state', 'in', ('passed', 'failed'))]).filtered(
                    lambda i: self._within(i.date, options))
            passed = len(decided.filtered(lambda i: i.state == 'passed'))
            reports = self.env['ncollection.construction.ncr'].sudo().search([('project_id', '=', project.id)])
            is_open = reports.filtered(lambda r: r.state != 'closed')
            late = is_open.filtered(lambda r: r.due_date and r.due_date < options['date_to'])
            rows.append(self._row([project.display_name, len(decided), passed, len(decided) - passed,
                                   100.0 * passed / len(decided) if decided else 0.0, len(reports), len(is_open), len(late)], None, project))
        return [c(_("Project")), c(_("Decisions"), N), c(_("Passed"), N), c(_("Failed"), N), c(_("Accepted %"), P),
                c(_("Non-conformances"), N), c(_("Open"), N), c(_("Late"), N)], rows, _(
            "Accepted % is passed over all decisions, re-inspections included.")

    def _report_profitability(self, projects, options):
        _, c, rows = self.env._, self._c, []
        for project in projects:
            f = self.env['ncollection.construction.cost'].sudo()._summary(project, options['date_to'])
            rows.append(self._row([project.display_name, f['revised'], f['revenue'], f['actual'], f['profit'],
                                   100.0 * f['profit'] / f['revenue'] if f['revenue'] else 0.0,
                                   f['forecast_margin'] if f['forecast_known'] else None],
                                  project.company_id.currency_id, project))
        return [c(_("Project")), c(_("Contract value"), M), c(_("Recognised revenue"), M), c(_("Actual cost"), M),
                c(_("Profit to date"), M), c(_("Profit %"), P), c(_("Margin at completion"), M)], rows, _(
            "Recognised revenue is what is posted on income accounts of the project's cost centre, by the approved policy.")

    def _report_custodies(self, projects, options):
        _, c = self.env._, self._c
        custodies = self.env['ncollection.construction.custody'].sudo().search([
            ('project_id', 'in', projects.ids), ('state', '=', options['status']) if options['status']
            else ('state', 'in', ('approved', 'closed')), ('date', '<=', options['date_to'])], order='date, id')
        rows = [self._row([x.name, x.partner_id.display_name, self._state(x, 'holder_type'), x.site or '', x.project_id.display_name, x.date,
                           x.disbursed_amount, x.spent_amount, x.returned_amount, x.balance, x.overdue_days], x.currency_id, x)
                for x in custodies if not options['partner_ids'] or x.partner_id.id in options['partner_ids']]
        return [c(_("Custody")), c(_("Holder")), c(_("Holder type")), c(_("Site")), c(_("Project")), c(_("Date"), D), c(_("Paid out"), M),
                c(_("Settled"), M), c(_("Returned"), M), c(_("Still held"), M), c(_("Days late"), N)], rows, _(
            "Money still held is cash, not a cost. Only the settled part is a cost.")

    def _report_payments(self, projects, options):
        _, c = self.env._, self._c
        requests = self.env['ncollection.construction.payment.request'].sudo().search([
            ('project_id', 'in', projects.ids), ('state', '=', options['status']) if options['status']
            else ('state', 'in', ('submitted', 'approved'))], order='date, id')
        rows = [self._row([x.name, self._state(x, 'kind'), x.partner_id.display_name, x.project_id.display_name, x.date, x.amount, x.paid_amount,
                           x.amount - x.paid_amount, self._state(x), x.next_approval or ''], x.currency_id, x)
                for x in requests if self._within(x.date, options)
                and (not options['partner_ids'] or x.partner_id.id in options['partner_ids'])]
        return [c(_("Request")), c(_("Type")), c(_("Pay to")), c(_("Project")), c(_("Date"), D), c(_("Amount"), M), c(_("Paid"), M),
                c(_("Left"), M), c(_("Status")), c(_("Waiting for"))], rows, _("Requests in review and approved, unless another status is chosen.")
