# -*- coding: utf-8 -*-
"""Construction contracts on the web portal.

A portal user has NO right on any Construction model. Every route here first finds the contract among those that name
this user (``portal_partner_ids``), and only then reads it with server rights; the pages receive the plain values built
in :meth:`_page`, never a record. What the contract does not share (amounts, the owner side of a subcontract, the
subcontractor behind an owner's work, costs) is left out on the server."""
import math
import re

from odoo import Command, fields, http
from odoo.exceptions import UserError, ValidationError
from odoo.http import content_disposition, request
from odoo.tools import format_date

from odoo.addons.portal.controllers.portal import CustomerPortal

P = 'ncollection.construction.'
LIVE = ('approved', 'completed', 'closed')
REPORTS = {'certificate': 'ncollection_construction.report_certificate',
           'measurement': 'ncollection_construction.report_measurement',
           'variation': 'ncollection_construction.report_variation'}
WAITING_REQUESTS = 5


class ConstructionPortal(CustomerPortal):

    # ------------------------------------------------------------------ who sees what
    def _construction_contracts(self, domain=()):
        """The live contracts that name this user. Empty when the plan no longer has Construction."""
        env = request.env
        Contract = env[P + 'contract'].sudo()
        partner = env.user.partner_id
        if env.user._is_public() or not partner \
                or Contract._name in env['ir.ui.menu']._ncollection_blocked_models_cached():
            return Contract.browse()
        return Contract.search([('portal_partner_ids', 'in', partner.ids), ('state', 'in', LIVE), *domain],
                               order='date desc, id desc')

    def _construction_contract(self, contract_id):
        contract = self._construction_contracts([('id', '=', contract_id)])
        if not contract:
            raise request.not_found()
        return contract

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if 'construction_count' in counters:
            values['construction_count'] = len(self._construction_contracts())
        return values

    # ------------------------------------------------------------------ what a page shows
    def _label(self, record, name='state'):
        return dict(record._fields[name]._description_selection(request.env)).get(record[name], '')

    def _shown(self, value, kind, currency):
        return request.env[P + 'printable'].sudo()._show(value, kind, currency)

    def _head(self, contract):
        return {'id': contract.id, 'name': contract.name, 'title': contract.title,
                'project': contract.project_id.display_name, 'company': contract.company_id.name,
                'state': self._label(contract), 'percent': round(min(max(contract.certified_percent, 0.0), 100.0), 1),
                'date': format_date(request.env, contract.date) if contract.date else '',
                'end': format_date(request.env, contract.date_end) if contract.date_end else '',
                'value': '%s %s' % (self._shown(contract.revised_amount, 'money', contract.currency_id),
                                    contract.currency_id.name) if contract.portal_prices else ''}

    def _measurements(self, contract):
        """Its measurements; for a subcontract also its part of the work measured on the owner's contract."""
        found = request.env[P + 'measurement'].sudo().search([
            '|', ('contract_id', '=', contract.id), ('subcontract_id', '=', contract.id),
            ('is_opening', '=', False), '|', ('state', '=', 'approved'),
            '&', ('from_portal', '=', True), '&', ('state', 'in', ('submitted', 'rejected')),
            # what a subcontractor sent is his until the contractor accepts it
            ('subcontract_id', 'in', (False, contract.id))], limit=100)
        return found

    def _certificates(self, contract):
        return contract.certificate_ids.filtered(lambda c: c.state == 'approved' and not c.is_opening)

    def _variations(self, contract):
        return contract.variation_ids.filtered(lambda v: v.state == 'approved' or v.from_portal)

    def _open_items(self, contract):
        """[(item of this contract, item it is measured on)]: a share of the owner's BOQ is measured there."""
        return [(item, item.source_item_id or item)
                for item in contract.boq_id.line_ids.filtered(lambda x: x.kind == 'item').item_id]

    def _page(self, contract):
        money, env = contract.currency_id, request.env

        def show(value, kind='money'):
            return self._shown(value, kind, money)
        priced = contract.portal_prices
        figures = [(env._("Contract value"), contract.revised_amount), (env._("Certified"), contract.certified_amount),
                   (env._("Invoiced"), contract.invoiced_amount), (env._("Paid"), contract.paid_amount),
                   (env._("Open balance"), contract.due_amount), (env._("Retention held"), contract.retention_balance),
                   (env._("Advance to recover"), contract.advance_balance)] if priced else []
        rows = []
        for item, _measured in self._open_items(contract):
            whole = item.planned_qty
            rows.append({'id': item.id, 'code': item.code, 'name': item.name, 'unit': item.uom_id.name,
                         'planned': show(whole, 'qty'), 'accepted': show(item.accepted_qty, 'qty'),
                         'certified': show(item.certified_qty, 'qty'),
                         'percent': round(min(max(100.0 * item.accepted_qty / whole, 0.0), 100.0), 1) if whole else 0})
        own = self._measurements(contract)
        return {
            'contract': self._head(contract), 'currency': money.name,
            'figures': [(label, show(value)) for label, value in figures], 'items': rows,
            'certificates': [{
                'id': c.id, 'name': c.name, 'kind': self._label(c, 'kind'), 'date': format_date(env, c.date),
                'amount': show(c.net_amount) if priced else '', 'paid': show(c.paid_amount) if priced else '',
            } for c in self._certificates(contract)],
            'measurements': [{
                'id': m.id, 'name': m.name, 'date': format_date(env, m.date), 'state': self._label(m),
                'count': len(m.line_ids), 'pdf': m.contract_id == contract and m.state == 'approved'} for m in own],
            'variations': [{
                'id': v.id, 'name': v.name, 'title': v.title, 'date': format_date(env, v.date),
                'state': self._label(v), 'pdf': v.state == 'approved',
                'amount': show(v.amount_delta) if priced and v.state == 'approved' else ''}
                for v in self._variations(contract)],
            'may_send': contract.portal_requests and contract.state == 'approved',
            'waiting': any(m.state == 'submitted' for m in own)}

    # ------------------------------------------------------------------ pages
    @http.route('/my/construction', type='http', auth='user', website=True, sitemap=False)
    def portal_construction(self, state='', sortby='date', **_ignored):
        contracts = self._construction_contracts([('state', '=', state)] if state in LIVE else [])
        if sortby == 'name':
            contracts = contracts.sorted('name')
        elif sortby == 'progress':
            contracts = contracts.sorted('certified_percent', reverse=True)
        values = self._prepare_portal_layout_values()
        values.update({'page_name': 'construction', 'contracts': [self._head(c) for c in contracts],
                       'chosen_state': state if state in LIVE else '',
                       'chosen_sort': sortby if sortby in ('name', 'progress') else 'date'})
        return request.render('ncollection_construction.portal_contracts', values)

    def _show_contract(self, contract, error='', entered=None):
        values = self._prepare_portal_layout_values()
        values.update({'page_name': 'construction_contract', 'error': error, 'entered': entered or {},
                       'sent': request.params.get('sent') in ('measurement', 'variation')
                       and request.params['sent'] or '', **self._page(contract)})
        return request.render('ncollection_construction.portal_contract', values)

    @http.route('/my/construction/<int:contract_id>', type='http', auth='user', website=True, sitemap=False)
    def portal_construction_contract(self, contract_id, **_ignored):
        return self._show_contract(self._construction_contract(contract_id))

    @http.route('/my/construction/<int:contract_id>/<string:kind>/<int:record_id>/pdf', type='http', auth='user',
                website=True, sitemap=False, readonly=False)
    def portal_construction_pdf(self, contract_id, kind, record_id, **_ignored):
        contract = self._construction_contract(contract_id)
        shared = {'certificate': self._certificates, 'measurement': self._measurements,
                  'variation': self._variations}.get(kind)
        record = shared(contract).filtered(lambda r: r.id == record_id) if shared else None
        # a sheet of the owner's contract is not for the subcontractor whose work is on it
        if not record or record.state != 'approved' or record.contract_id != contract:
            raise request.not_found()
        Report = request.env['ir.actions.report'].sudo().with_company(contract.company_id).with_context(
            nc_portal=True, nc_hide_prices=not contract.portal_prices)
        content = Report._render_qweb_pdf(REPORTS[kind], record.ids)[0]
        return request.make_response(content, headers=[
            ('Content-Type', 'application/pdf'), ('Content-Length', len(content)), ('Cache-Control', 'no-store'),
            ('X-Content-Type-Options', 'nosniff'),
            ('Content-Disposition', content_disposition(record._nc_print_filename() + '.pdf'))])

    # ------------------------------------------------------------------ what a portal user may send
    def _sending(self, contract_id):
        contract = self._construction_contract(contract_id)
        if not contract.portal_requests or contract.state != 'approved':
            raise request.not_found()
        contract._construction_lock()               # two clicks: the second finds the first
        return contract.with_context(mail_create_nosubscribe=True)

    def _tell_manager(self, document, summary):
        manager = document.project_id.user_id
        if manager:
            document.activity_schedule('mail.mail_activity_data_todo', user_id=manager.id, summary=summary)

    @http.route('/my/construction/<int:contract_id>/measurement', type='http', auth='user', website=True,
                methods=['POST'], sitemap=False)
    def portal_construction_measure(self, contract_id, **post):
        contract, env = self._sending(contract_id), request.env
        entered = {key[4:]: value for key, value in post.items() if key.startswith('qty_') and value.strip()}
        try:
            with env.cr.savepoint():
                self._create_measurements(contract, entered, (post.get('note') or '').strip()[:1000])
        except (UserError, ValidationError) as error:
            return self._show_contract(contract, error=error.args[0], entered=entered)
        return request.redirect('/my/construction/%d?sent=measurement' % contract.id)

    def _create_measurements(self, contract, entered, note):
        env = request.env
        if any(m.state == 'submitted' for m in self._measurements(contract)):
            raise UserError(env._("Your last measurement is still in review."))
        lines = {}
        for item, measured in self._open_items(contract):
            value = entered.get(str(item.id))
            if not value:
                continue
            try:
                # 1,800 is how the page itself writes a thousand; 1,5 is one and a half
                grouped = re.fullmatch(r'\s*\d{1,3}(,\d{3})+(\.\d*)?\s*', value)
                quantity = float(value.replace(',', '' if grouped else '.'))
            except ValueError:
                quantity = math.nan
            if not math.isfinite(quantity) or quantity < 0:
                raise UserError(env._("%s: enter a positive number.", item.code))
            if quantity:
                lines.setdefault(measured.contract_id, []).append(Command.create({
                    'item_id': measured.id,
                    'quantity': item.uom_id._compute_quantity(quantity, measured.uom_id, round=False)}))
        if not lines:
            raise UserError(env._("Enter the quantity of at least one item."))
        for target, commands in lines.items():
            sheet = env[P + 'measurement'].sudo().with_context(mail_create_nosubscribe=True).create({
                'contract_id': target.id, 'subcontract_id': contract.id if target != contract else False,
                'engineer_id': (target.project_id.user_id or target.create_uid).id, 'note': note, 'from_portal': True,
                'date': fields.Date.context_today(env.user), 'line_ids': commands})
            for line in sheet.line_ids:
                if line.uom_id.compare(line.quantity, line.allowed_qty) > 0:
                    raise UserError(env._("%s: more than what is left of the contract.", line.item_id.code))
            sheet.action_submit()
            self._tell_manager(sheet, env._("Measurement sent from the portal"))

    @http.route('/my/construction/<int:contract_id>/variation', type='http', auth='user', website=True,
                methods=['POST'], sitemap=False)
    def portal_construction_variation(self, contract_id, title='', reason='', **_ignored):
        contract, env = self._sending(contract_id), request.env
        title, reason = title.strip()[:200], reason.strip()[:4000]
        waiting = contract.variation_ids.filtered(lambda v: v.from_portal and v.state in ('draft', 'submitted'))
        error = ''
        if not title or not reason:
            error = env._("Write what is asked for and why.")
        elif len(waiting) >= WAITING_REQUESTS:
            error = env._("Your earlier requests are still waiting for an answer.")
        if error:
            return self._show_contract(contract, error=error, entered={'title': title, 'reason': reason})
        request_ = env[P + 'variation'].sudo().with_context(mail_create_nosubscribe=True).create({
            'contract_id': contract.id, 'title': title, 'reason': reason, 'from_portal': True,
            'origin': 'owner' if contract.direction == 'owner' else 'contractor'})
        self._tell_manager(request_, env._("Variation asked for on the portal"))
        return request.redirect('/my/construction/%d?sent=variation' % contract.id)
