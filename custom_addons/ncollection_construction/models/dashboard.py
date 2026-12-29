# -*- coding: utf-8 -*-
"""The first screen of Construction: where the contracts stand, what waits, and what to start. Only what the user may
open is counted; money needs the Prices detail, and owner contracts are never added to subcontracts."""
from odoo import api, fields, models
from odoo.exceptions import AccessError

P = 'ncollection.construction.'
SHOWN = 10


class ConstructionDashboard(models.AbstractModel):
    _name = 'ncollection.construction.dashboard'
    _description = 'Construction dashboard'

    @api.model
    def data(self, filters=None):
        user = self.env.user
        if not user.has_group('ncollection_construction.group_reader'):
            raise AccessError(self.env._("Your Construction role does not allow this."))
        Contract = self.env[P + 'contract']
        Contract.check_access('read')               # the plan of the workspace too
        filters = filters if isinstance(filters, dict) else {}

        def chosen(name):
            value = filters.get(name)
            return int(value) if str(value).isdigit() else 0
        project, contract = chosen('project'), chosen('contract')
        side = filters.get('side') if filters.get('side') in ('owner', 'subcontract') else ''
        base = [('company_id', 'in', self.env.companies.ids)]
        everything = Contract.search(base, order='date desc, id desc')
        domain = base + ([('project_id', '=', project)] if project else []) \
            + ([('id', '=', contract)] if contract else []) + ([('direction', '=', side)] if side else [])
        contracts = Contract.search(domain, order='date desc, id desc')
        live = contracts.filtered(lambda c: c.state in ('approved', 'completed'))
        priced = user.has_group('ncollection_construction.group_price')
        running = live.filtered(lambda c: c.state == 'approved')
        offered = everything.filtered(lambda c: (not project or c.project_id.id == project)
                                      and (not side or c.direction == side))
        return {
            'projects': [{'id': p.id, 'name': p.display_name}
                         for p in everything.sudo().project_id.sorted('display_name')],
            'contracts': [{'id': c.id, 'name': c.display_name} for c in offered],
            'sides': self._sides(live) if priced else [],
            'counts': {'running': len(running), 'completed': len(live - running),
                       'waiting': len(contracts.filtered(lambda c: c.state in ('draft', 'submitted', 'rejected')))},
            'rows': [self._line(c, priced) for c in running[:SHOWN]], 'more': max(len(running) - SHOWN, 0),
            'pending': self._pending(contracts), 'create': self._create(),
            'alerts': self._alerts(running)}

    def _sides(self, contracts):
        """One group of figures per side and currency; nothing is converted or mixed."""
        labels = {'owner': self.env._("Owner contracts"), 'subcontract': self.env._("Subcontracts")}
        names = [('revised_amount', self.env._("Contract value")), ('certified_amount', self.env._("Certified")),
                 ('invoiced_amount', self.env._("Invoiced")), ('paid_amount', self.env._("Paid")),
                 ('due_amount', self.env._("Open balance")), ('retention_balance', self.env._("Retention held")),
                 ('advance_balance', self.env._("Advance to recover"))]
        return [{'key': '%s-%s' % (side, currency.id), 'label': labels[side], 'currency': currency.name,
                 'digits': currency.decimal_places, 'count': len(group),
                 'figures': [{'label': label, 'value': sum(group.mapped(name))} for name, label in names]}
                for (side, currency), group in sorted(
                    contracts.grouped(lambda c: (c.direction, c.currency_id)).items(),
                    key=lambda g: (g[0][0] != 'owner', g[0][1].name))]

    def _line(self, contract, priced):
        currency = contract.currency_id
        return {'id': contract.id, 'name': contract.name, 'title': contract.title,
                'party': contract.partner_id.sudo().display_name, 'project': contract.project_id.sudo().display_name,
                'side': contract.direction, 'percent': contract.certified_percent,
                'money': {'value': contract.revised_amount, 'certified': contract.certified_amount,
                          'currency': currency.name, 'digits': currency.decimal_places} if priced else None}

    def _pending(self, contracts):
        """Documents that wait for somebody. Each opens as the list it counts."""
        queues = [
            ('measurement', self.env._("Measurements in preparation"), [('state', 'in', ('draft', 'rejected'))]),
            ('measurement', self.env._("Measurements to review"), [('state', '=', 'submitted')]),
            ('certificate', self.env._("Certificates in preparation"), [('state', 'in', ('draft', 'rejected'))]),
            ('certificate', self.env._("Certificates to review"), [('state', '=', 'submitted')]),
            ('certificate', self.env._("Certificates to invoice"), [
                ('state', '=', 'approved'), ('move_id', '=', False), ('is_opening', '=', False),
                ('reversal_of_id', '=', False), ('reversed_by_id', '=', False)]),
            ('variation', self.env._("Variations waiting for a decision"),
             [('state', 'in', ('draft', 'submitted', 'rejected'))])]
        result = []
        for index, (model, label, domain) in enumerate(queues):
            Model = self.env[P + model]
            if Model.has_access('read'):
                domain = domain + [('contract_id', 'in', contracts.ids)]
                result.append({'key': index, 'label': label, 'model': Model._name, 'domain': domain,
                               'count': Model.search_count(domain)})
        return result

    def _create(self):
        offers = [('contract', self.env._("Owner contract"), {'default_direction': 'owner'}),
                  ('contract', self.env._("Subcontract"), {'default_direction': 'subcontract'}),
                  ('measurement', self.env._("Site measurement"), {}),
                  ('certificate', self.env._("Payment certificate"), {}),
                  ('variation', self.env._("Variation order"), {})]
        return [{'key': index, 'label': label, 'model': P + model, 'context': context}
                for index, (model, label, context) in enumerate(offers) if self.env[P + model].has_access('create')]

    def _alerts(self, contracts):
        today, found = fields.Date.context_today(self), []
        for contract in contracts.filtered(lambda c: c.date_end and c.date_end < today).sorted('date_end')[:SHOWN]:
            found.append({'key': 'late-%s' % contract.id, 'id': contract.id, 'text': self.env._(
                "%(contract)s: %(days)s days past its end date, %(percent)s%% certified", contract=contract.name,
                days=(today - contract.date_end).days, percent=round(contract.certified_percent, 1))})
        return found
