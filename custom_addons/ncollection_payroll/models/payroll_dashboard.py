# -*- coding: utf-8 -*-
"""The Payroll dashboard: what stands between today and a correct pay run, and where the last runs are.

An officer gets the figures and the employee names of their own scope only (the same three conditions as the record
rules); batches, legal parameters and accounts are shown to payroll managers."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    @api.model
    def _nc_scope_domain(self):
        domain = [('company_id', '=', self.env.company.id)]
        if self.env.user.has_group('payroll.group_payroll_manager'):
            return domain
        uid = self.env.uid
        return domain + ['|', '|', ('user_id', '=', uid), ('nc_payroll_officer_ids', 'in', uid),
                         ('department_id.manager_id.user_id', '=', uid)]

    @api.model
    def nc_payroll_dashboard(self):
        if not self.env.user.has_group('payroll.group_payroll_user'):
            raise AccessError(self.env._('The payroll dashboard is for payroll officers and managers.'))
        manager = self.env.user.has_group('payroll.group_payroll_manager')
        # sudo after the scope is fixed: contract dates and bank accounts are HR administrator fields
        employees = self.env['hr.employee'].sudo().search(self._nc_scope_domain())
        warnings = self._nc_employee_warnings(employees)
        warnings += self._nc_document_warnings(manager)
        if manager:
            warnings += self._nc_setup_warnings()
        rank = {'danger': 0, 'warning': 1, 'info': 2}
        return {'manager': manager, 'period': self._nc_period_card(manager), 'company': self.env.company.name,
                'tiles': self._nc_tiles(employees, manager),
                'warnings': sorted((w for w in warnings if w['count']), key=lambda w: rank[w['level']]),
                'months': self._nc_months(), 'runs': self._nc_recent_runs() if manager else []}

    # ------------------------------------------------------------------ helpers
    @api.model
    def _nc_warning(self, key, level, title, records, name=None, action=None, hint=''):
        """One line of the warnings list; ``action`` opens exactly these records, as the user."""
        records = records.exists()
        return {'key': key, 'level': level, 'title': title, 'hint': hint, 'count': len(records),
                'names': [r.display_name for r in records[:3]],
                'action': action or {'name': name or title, 'res_model': records._name,
                                     'domain': [('id', 'in', records.ids)]}}

    @api.model
    def _nc_settings_action(self):
        """Company settings are changed on the payroll screen: a payroll manager cannot write the company form."""
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            return None
        return {'name': self.env._('Payroll Settings'), 'res_model': 'ncollection.payroll.settings', 'target': 'new'}

    @api.model
    def _nc_employee_warnings(self, employees):
        today = fields.Date.context_today(self)
        company = self.env.company
        soon = today + timedelta(days=company.nc_contract_notice_days)
        papers_soon = today + timedelta(days=company.nc_papers_notice_days)
        no_contract = employees.filtered(lambda e: not e.version_id.contract_date_start or (
            e.version_id.contract_date_end and e.version_id.contract_date_end < today))
        running = employees - no_contract
        no_pay = running.filtered(lambda e: not e.version_id.struct_id or e.version_id.wage <= 0)
        no_bank = running.filtered(lambda e: not e.bank_account_ids)
        untrusted = running.filtered(lambda e: e.bank_account_ids and not all(
            e.bank_account_ids.mapped('allow_out_payment')))
        ending = running.filtered(lambda e: e.version_id.contract_date_end and e.version_id.contract_date_end <= soon)
        papers = employees.filtered(lambda e: any(
            day and day <= papers_soon for day in (e.work_permit_expiration_date, e.visa_expire)))
        owing = ending.filtered(lambda e: self.env['ncollection.payroll.loan'].sudo().search_count(
            [('employee_id', '=', e.id), ('state', '=', 'approved')], limit=1))
        schemes = self.env['ncollection.payroll.insurance.scheme'].sudo().search_count([
            ('country_code', '=', company.country_id.code), ('applies_to', 'in', ('nationals', 'foreigners'))], limit=1)
        no_nation = running.filtered(lambda e: schemes and not e.country_id and not e.version_id.nc_insurance_exempt
                                     and not e.version_id.nc_insurance_scheme_id)
        warn = self._nc_warning
        return [
            warn('leaving_loan', 'danger', self.env._('Employees about to leave who still owe a loan'), owing,
                 hint=self.env._('The last payslip takes only the installments due.')),
            warn('no_contract', 'danger', self.env._('Employees without a running contract'), no_contract,
                 hint=self.env._('They get no payslip.')),
            warn('no_pay', 'danger', self.env._('Contracts without a salary or a salary structure'), no_pay),
            warn('no_nation', 'warning', self.env._('Employees without a nationality'), no_nation,
                 hint=self.env._('The social insurance of this country depends on it.')),
            warn('no_bank', 'warning', self.env._('Employees without a bank account'), no_bank,
                 hint=self.env._('Their salary cannot be sent to a bank.')),
            warn('untrusted', 'warning', self.env._('Bank accounts not trusted for payments yet'), untrusted),
            warn('ending', 'info', self.env._('Contracts that end within %s days', company.nc_contract_notice_days),
                 ending),
            warn('papers', 'warning', self.env._('Work permits or visas expired or about to expire'), papers),
        ]

    @api.model
    def _nc_document_warnings(self, manager):
        company = ('company_id', '=', self.env.company.id)
        warn = self._nc_warning
        slips = self.search([company, ('state', 'in', ('draft', 'verify'))])
        negative = slips.filtered(lambda s: s._nc_net() < 0)
        loans = self.env['ncollection.payroll.loan'].search([company, ('state', '=', 'submitted')])
        first = self.env.company.nc_payroll_first_month
        early = slips.filtered(lambda s: first and s.date_from < first.replace(day=1))
        result = [
            warn('early', 'danger', self.env._('Payslips before the first payroll month'), early),
            warn('negative', 'danger', self.env._('Payslips with a negative net salary'), negative),
            warn('loans', 'info', self.env._('Loans and advances waiting for approval'), loans),
        ]
        if manager:
            Run = self.env['hr.payslip.run']
            waiting = Run.search([company, ('nc_approval_state', '=', 'submitted')])
            unpaid = Run.search([company, ('state', '=', 'close')], limit=100).filtered(
                lambda r: r.nc_payment_state in ('not_paid', 'partial'))
            result += [
                warn('approve', 'warning', self.env._('Batches waiting for approval'), waiting),
                warn('unpaid', 'warning', self.env._('Confirmed batches not fully paid'), unpaid),
            ]
        return result

    @api.model
    def _nc_setup_warnings(self):
        company = self.env.company
        warn = self._nc_warning
        used = self.env['hr.payslip'].search([('company_id', '=', company.id), ('state', 'in', ('draft', 'verify'))])
        unverified = used.nc_parameter_ids.filtered(lambda p: not p.verified)
        structures = self.env['hr.version'].sudo().search([
            ('company_id', '=', company.id), ('struct_id', '!=', False), ('employee_id', '!=', False)]).struct_id
        rules = structures.get_structure_with_parents().get_all_rules().with_company(company)
        # GROSS is a subtotal: it is never booked
        silent = {'GROSS'} | self._nc_unused_rule_codes()
        unbooked = rules.filtered(lambda r: r.code not in silent and not r.account_debit and not r.account_credit)
        net = rules.filtered(lambda r: r.code == 'NET' and r.account_credit
                             and r.account_credit.account_type != 'liability_payable')
        return [
            warn('schedule', 'info', self.env._('Choose the closing day of the payroll'),
                 company if not company.nc_payroll_closing_day else company.browse(),
                 action=self._nc_settings_action(), hint=self.env._('The dashboard then counts the days left.')),
            warn('journal', 'danger', self.env._('The company has no salary journal'),
                 company if not company.nc_payroll_journal_id else company.browse(),
                 action=self._nc_settings_action()),
            warn('unverified', 'warning', self.env._('Legal parameters in use that nobody has verified'), unverified),
            warn('unbooked', 'info', self.env._('Salary rules without an account'), unbooked),
            warn('net_account', 'info', self.env._(
                'Net salary on an account payments cannot settle (choose a Payable account)'), net),
        ]

    @api.model
    def _nc_unused_rule_codes(self):
        """Rules that never give a figure with the settings of the company: no account is asked for them."""
        company, unused = self.env.company, set()
        if not company.nc_provision_eos:
            unused.add('EOS_PROVISION')
        if not company.nc_provision_leave:
            unused.add('LEAVE_PROVISION')
        if not company.nc_annual_leave_type_id:
            unused.add('LEAVE_PAY')
        if not self.env['hr.version'].sudo().search_count([
                ('company_id', '=', company.id), ('nc_eos_scheme', '=', 'company')], limit=1) \
                and not self.env['ncollection.payroll.parameter'].sudo().search_count([
                    ('code', '=', '%s_EOS_TIERS' % (company.country_id.code or '').upper())], limit=1):
            unused.add('EOS')
        if not self.env['ncollection.payroll.insurance.scheme'].sudo().search_count([
                ('country_code', '=', (company.country_id.code or '').upper())], limit=1):
            unused |= {'INS_EE', 'INS_ER'}
        return unused

    # ------------------------------------------------------------------ figures
    @api.model
    def _nc_period_card(self, manager):
        """This month: its batch, and the days left until the closing day."""
        today, company = fields.Date.context_today(self), self.env.company
        first = today.replace(day=1)
        last = first + relativedelta(months=1, days=-1)
        closing = last.replace(day=min(company.nc_payroll_closing_day, last.day)) \
            if company.nc_payroll_closing_day else False
        run = self.env['hr.payslip.run'].search([
            ('company_id', '=', company.id), ('date_start', '<=', last), ('date_end', '>=', first)],
            order='id desc', limit=1) if manager else self.env['hr.payslip.run']
        return {'month': fields.Date.to_string(first), 'closing': fields.Date.to_string(closing) if closing else False,
                'days_left': (closing - today).days if closing else 0, 'can_create': manager and not run,
                'run': {'id': run.id, 'name': run.name, 'closed': run.state == 'close'} if run else False}

    @api.model
    def _nc_tiles(self, employees, manager):
        company = ('company_id', '=', self.env.company.id)
        money = self.env.company.currency_id.format
        open_slips = self.search([company, ('state', 'in', ('draft', 'verify'))])
        to_pay = self.search([company, ('state', '=', 'done'), ('nc_payment_state', 'in', ('not_paid', 'partial'))])
        loans = self.env['ncollection.payroll.loan'].search([company, ('state', '=', 'approved')])
        running = self.env['ncollection.payroll.adjustment'].search([company, ('state', '=', 'running')])

        def tile(key, label, value, model, domain, note=''):
            return {'key': key, 'label': label, 'value': value, 'note': note,
                    'action': {'name': label, 'res_model': model, 'domain': domain}}
        return [
            tile('employees', self.env._('Employees'), len(employees), 'hr.employee', [('id', 'in', employees.ids)]),
            tile('open', self.env._('Payslips in preparation'), len(open_slips), 'hr.payslip',
                 [('id', 'in', open_slips.ids)]),
            tile('to_pay', self.env._('Salaries to pay'), money(sum(s._nc_open_salary() for s in to_pay)),
                 'hr.payslip', [('id', 'in', to_pay.ids)], self.env._('%s payslips', len(to_pay)) if to_pay else ''),
            tile('loans', self.env._('Loans still owed'), money(sum(loans.mapped('balance'))),
                 'ncollection.payroll.loan', [('id', 'in', loans.ids)],
                 self.env._('%s loans', len(loans)) if loans else ''),
            tile('adjustments', self.env._('Running bonuses and deductions'), len(running),
                 'ncollection.payroll.adjustment', [('id', 'in', running.ids)]),
        ]

    def _nc_open_salary(self):
        """What is still owed on a confirmed payslip."""
        lines = self.sudo()._nc_salary_payable_lines()
        return abs(sum(lines.mapped('amount_residual'))) if lines else self._nc_net()

    @api.model
    def _nc_months(self):
        """Net and gross of the confirmed payslips of the last six months, the current one included."""
        first = fields.Date.context_today(self).replace(day=1) - relativedelta(months=5)
        slips = self.search([('company_id', '=', self.env.company.id), ('state', '=', 'done'),
                             ('date_to', '>=', first)])
        result = []
        for index in range(6):
            start = first + relativedelta(months=index)
            lines = slips.filtered(lambda s, d=start: (s.date_to.year, s.date_to.month) == (d.year, d.month)).line_ids
            net = sum(lines.filtered(lambda ln: ln.code == 'NET').mapped('total'))
            result.append({'month': fields.Date.to_string(start), 'net': net,
                           'label': self.env.company.currency_id.format(net)})
        top = max((m['net'] for m in result), default=0.0)
        for month in result:
            month['share'] = round(100.0 * max(month['net'], 0.0) / top, 1) if top > 0 else 0.0
        return result

    @api.model
    def _nc_recent_runs(self):
        runs = self.env['hr.payslip.run'].search([('company_id', '=', self.env.company.id)],
                                                 order='date_end desc, id desc', limit=6)
        approval = dict(runs._fields['nc_approval_state']._description_selection(self.env))
        payment = dict(runs._fields['nc_payment_state']._description_selection(self.env))
        money = self.env.company.currency_id.format
        return [{'id': run.id, 'name': run.name, 'count': len(run.slip_ids), 'net': money(run.nc_total_net),
                 'from': fields.Date.to_string(run.date_start), 'to': fields.Date.to_string(run.date_end),
                 'state': payment.get(run.nc_payment_state) or (
                     self.env._('Confirmed') if run.state == 'close' else approval[run.nc_approval_state]),
                 'tone': {'paid': 'success', 'partial': 'warning', 'not_paid': 'warning'}.get(
                     run.nc_payment_state, 'secondary')} for run in runs]
