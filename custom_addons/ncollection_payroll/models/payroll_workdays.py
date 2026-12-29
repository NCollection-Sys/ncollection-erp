# -*- coding: utf-8 -*-
"""The work-day register on a payslip: which days and hours were worked, on leave, or outside the contract.

The register is Odoo's own (``hr.work.entry``, generated from the contract's working schedule, the validated time off
and the public holidays; HR corrects it on its calendar). Every Compute reads it again and writes one worked-days line
per time type, with its share of the pay.

What the register changes in the pay (time off itself is paid by the leave rules, never twice):
  type with a rate under 100 %   the missing share of the hours is added to UNPAID_DAYS
  type with a rate over 100 %    the extra share goes to EXTRA_HOURS (hours x rate)
  type "added to monthly pay"    all its hours go to EXTRA_HOURS; the generic Overtime type to OVERTIME_HOURS
  premium per hour / per day     an amount set on the type by the company, to PREMIUM
Part of a month: the days outside the contract, and a salary changed inside the month, are counted day by day
(``nc_part_month``). Leave validated after its month was confirmed is settled on the next payslip when the company
turns it on (``nc_late_leave``); the ledger makes the same day count once, in both directions."""
from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_is_zero

DAY = timedelta(days=1)
OVERTIME_CODES = ('OVERTIME_HOURS', 'OVERTIME_NIGHT_HOURS', 'OVERTIME_REST_HOURS')


class HrWorkEntryType(models.Model):
    _inherit = 'hr.work.entry.type'

    nc_premium_hour = fields.Float('Premium per hour', company_dependent=True,
                                   help="Amount paid on top of the salary for each hour of this type.")
    nc_premium_day = fields.Float('Premium per day', company_dependent=True,
                                  help="Amount paid on top of the salary for each day with this type.")

    @api.constrains('nc_premium_hour', 'nc_premium_day', 'amount_rate')
    def _check_nc_premium(self):
        if self.filtered(lambda t: min(t.nc_premium_hour, t.nc_premium_day, t.amount_rate) < 0):
            raise ValidationError(self.env._("The rate and the premium of a time type cannot be negative."))


class HrWorkEntry(models.Model):
    _inherit = 'hr.work.entry'

    _NC_SETTLED = frozenset({'date', 'duration', 'employee_id', 'version_id', 'work_entry_type_id', 'active', 'state'})

    def write(self, vals):
        """A validated entry was paid by a confirmed payslip: only cancelling the payslip opens it again."""
        if self._NC_SETTLED & set(vals) and not self.env.su and self.filtered(lambda e: e.state == 'validated'):
            raise UserError(self.env._("These days are on a confirmed payslip. Cancel the payslip to change them."))
        return super().write(vals)


class HrVersion(models.Model):
    _inherit = 'hr.version'

    def _get_leave_work_entry_type(self, leave):
        """Time off and public holidays without a time type of their own still get the right kind of day."""
        kind = super()._get_leave_work_entry_type(leave)
        if kind or not leave:
            return kind
        status = leave[:1].holiday_id.holiday_status_id
        name = 'hr_work_entry.work_entry_type_leave'
        if not status:
            name = 'ncollection_payroll.time_type_public_holiday'
        elif status.unpaid:
            name = 'hr_work_entry.work_entry_type_unpaid_leave'
        elif status.nc_sick_leave:
            name = 'hr_work_entry.work_entry_type_sick_leave'
        return self.env.ref(name, raise_if_not_found=False) or self.env['hr.work.entry.type']


class HrPayslipWorkedDays(models.Model):
    _inherit = 'hr.payslip.worked_days'

    nc_type_id = fields.Many2one('hr.work.entry.type', string='Time type', ondelete='restrict')
    nc_display_code = fields.Char(related='nc_type_id.display_code', string='Badge')
    nc_color = fields.Integer(related='nc_type_id.color', string='Color')
    nc_currency_id = fields.Many2one(related='payslip_id.company_id.currency_id')
    nc_amount = fields.Monetary('Amount', currency_field='nc_currency_id')
    nc_employee_id = fields.Many2one(related='payslip_id.employee_id', store=True, string='Employee', index=True)
    nc_department_id = fields.Many2one(related='payslip_id.nc_department_id', store=True, string='Department')
    nc_date = fields.Date(related='payslip_id.date_from', store=True, string='Month')
    nc_state = fields.Selection(related='payslip_id.state', store=True, string='Payslip status')
    nc_company_id = fields.Many2one(related='payslip_id.company_id', store=True, string='Company')


class PayrollLateLeave(models.Model):
    _name = 'ncollection.payroll.late.leave'
    _description = 'Leave of an earlier month settled on a payslip'
    _order = 'id'

    payslip_id = fields.Many2one('hr.payslip', string='Settled on', required=True, ondelete='cascade', index=True)
    source_payslip_id = fields.Many2one('hr.payslip', string='Month of the leave', ondelete='set null')
    employee_id = fields.Many2one(related='payslip_id.employee_id', store=True, index=True)
    company_id = fields.Many2one(related='payslip_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date_from = fields.Date('Month', required=True)
    kind = fields.Selection([('unpaid', 'Unpaid leave'), ('sick', 'Sick leave')], required=True)
    days = fields.Float(help="Days of pay taken; negative when they are given back.")
    amount = fields.Monetary()


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_late_leave_ids = fields.One2many('ncollection.payroll.late.leave', 'payslip_id', 'Leave of earlier months',
                                        readonly=True)
    nc_worked_days = fields.Float('Paid days', compute='_compute_nc_worked', store=True)
    nc_worked_hours = fields.Float('Paid hours', compute='_compute_nc_worked', store=True)

    @api.depends('worked_days_line_ids.number_of_days', 'worked_days_line_ids.number_of_hours',
                 'worked_days_line_ids.nc_type_id')
    def _compute_nc_worked(self):
        for slip in self:
            lines = slip.worked_days_line_ids.filtered(
                lambda ln: ln.nc_type_id and ln.nc_type_id.amount_rate and not ln.nc_type_id.is_extra_hours
                and ln.code not in ('OUT', 'OVERTIME'))
            slip.nc_worked_days = sum(lines.mapped('number_of_days'))
            slip.nc_worked_hours = sum(lines.mapped('number_of_hours'))

    # ------------------------------------------------------------------ the register
    @api.model
    def get_worked_day_lines(self, contracts, date_from, date_to):
        """OCA counts the days again from the calendar when an employee is chosen; here Compute reads the register."""
        return []

    def _nc_work_entries(self, generate=False):
        """The entries of this payslip's employee in the period; ``generate`` first fills the days nobody made yet."""
        self.ensure_one()
        employee = self.employee_id.sudo()
        if generate:
            versions = employee._get_versions_with_contract_overlap_with_period(self.date_from, self.date_to).filtered(
                lambda v: v.active and v.resource_calendar_id and v.company_id == self.company_id)
            versions.generate_work_entries(self.date_from, self.date_to)
        return self.env['hr.work.entry'].sudo().search([
            ('employee_id', '=', employee.id), ('company_id', '=', self.company_id.id),
            ('date', '>=', self.date_from), ('date', '<=', self.date_to), ('state', '!=', 'cancelled')])

    def _nc_entries_in_contract(self, entries):
        """A manual entry outside every contract is never paid."""
        return entries.filtered(lambda e: self._nc_in_contract(e.version_id, e.date))

    def _nc_register(self, entries):
        """(unpaid days, extra hours, overtime hours, premium) the register adds to the pay."""
        unpaid = extra = overtime = premium = 0.0
        premium_days = set()
        for entry in self._nc_entries_in_contract(entries):
            kind = entry.work_entry_type_id.with_company(self.company_id)
            status = entry.leave_id.holiday_status_id
            hours = entry.duration
            if kind.nc_premium_hour:
                premium += hours * kind.nc_premium_hour
            if kind.nc_premium_day and (entry.date, kind.id) not in premium_days:
                premium_days.add((entry.date, kind.id))
                premium += kind.nc_premium_day
            if status and (status.unpaid or status.nc_sick_leave):
                continue                                    # paid (or not) by the leave rules
            if kind.code == 'OVERTIME':
                overtime += hours
            elif kind.is_extra_hours:
                extra += hours * kind.amount_rate
            elif kind.amount_rate > 1.0:
                extra += hours * (kind.amount_rate - 1.0)
            elif kind.amount_rate < 1.0:
                day_hours = entry.version_id.resource_calendar_id.hours_per_day or self.company_id.nc_payroll_day_hours
                unpaid += hours * (1.0 - kind.amount_rate) / (day_hours or 8.0)
        return round(unpaid, 4), round(extra, 4), round(overtime, 4), self.company_id.currency_id.round(premium)

    def _nc_build_worked_days(self):
        """One line per time type: days (each scheduled day counts once), hours."""
        self.ensure_one()
        if not self.contract_id:
            return
        entries = self._nc_entries_in_contract(self._nc_work_entries(generate=True))
        normal = entries.filtered(lambda e: not e.work_entry_type_id.is_extra_hours
                                  and e.work_entry_type_id.code != 'OVERTIME')
        day_total = defaultdict(float)
        for entry in normal:
            day_total[entry.date] += entry.duration
        found = defaultdict(lambda: [0.0, 0.0])
        for entry in normal:
            found[entry.work_entry_type_id][0] += entry.duration / day_total[entry.date]
            found[entry.work_entry_type_id][1] += entry.duration
        for entry in entries - normal:
            found[entry.work_entry_type_id][1] += entry.duration
        attended = sum(self.input_line_ids.filtered(lambda i: i.code in OVERTIME_CODES).mapped('amount'))
        overtime = self.env.ref('hr_work_entry.work_entry_type_overtime', raise_if_not_found=False)
        if overtime and attended > 0:
            found[overtime][1] = attended                   # attendances and register together
        outside = sum(not self._nc_in_contract(self._nc_version_on(day), day) for day in self._nc_days())
        out = self.env.ref('hr_work_entry.hr_work_entry_type_out_of_contract', raise_if_not_found=False)
        if out and outside:
            found[out][0] += outside
        rows = [(5, 0, 0)]
        for index, (kind, (days, hours)) in enumerate(sorted(
                found.items(), key=lambda item: (item[0].code != 'WORK100', item[0].sequence, item[0].id)), 1):
            rows.append((0, 0, {
                'name': kind.name or self.env._('Undefined time type'), 'code': kind.code or 'UNDEFINED',
                'sequence': index, 'nc_type_id': kind.id, 'number_of_days': round(days, 2),
                'number_of_hours': round(hours, 2), 'contract_id': self.contract_id.id}))
        self.worked_days_line_ids = rows

    def _nc_share_worked_days(self):
        """The pay of each line: together they are the basic salary after the part of the month and the days not
        paid, plus what the extra hours brought. Information only: no rule reads it."""
        self.ensure_one()

        def total(*codes):
            return sum(self.line_ids.filtered(lambda ln: ln.code in codes).mapped('total'))
        sick_days = sum(self.input_line_ids.filtered(lambda i: i.code == 'SICK_DAYS').mapped('amount'))
        sick_lost = sum(self.line_ids.filtered(lambda ln: ln.code == 'SICK').mapped('quantity'))
        sick_share = max(1.0 - sick_lost / sick_days, 0.0) if sick_days else 1.0
        extra = {'OVERTIME': total('OVERTIME', 'OVERTIME_NIGHT', 'OVERTIME_REST')}
        weights = {}
        for line in self.worked_days_line_ids:
            kind = line.nc_type_id
            if line.code == 'OUT' or line.code in extra or kind.is_extra_hours:
                continue
            is_sick = sick_days and kind.id in self._nc_sick_type_ids()
            weights[line] = line.number_of_hours * (sick_share if is_sick else min(kind.amount_rate, 1.0))
        base = total('BASIC', 'PRORATA', 'UNPAID', 'SICK')
        whole = sum(weights.values())
        rnd, left = self.company_id.currency_id.round, base
        paid = [line for line in weights if weights[line]]
        for line in self.worked_days_line_ids:
            line.nc_amount = extra.get(line.code, 0.0)
        for line in paid:
            line.nc_amount = left if line == paid[-1] else rnd(base * weights[line] / whole)
            left -= line.nc_amount
        extras = self.worked_days_line_ids.filtered(lambda ln: ln.nc_type_id.is_extra_hours and ln.code not in extra)
        weight = sum(ln.number_of_hours * ln.nc_type_id.amount_rate for ln in extras)
        for line in extras:
            line.nc_amount = rnd(total('EXTRA') * line.number_of_hours * line.nc_type_id.amount_rate / weight) \
                if weight else 0.0

    def _nc_sick_type_ids(self):
        kinds = self.env['hr.leave.type'].sudo().search([('nc_sick_leave', '=', True)]).work_entry_type_id
        sick = self.env.ref('hr_work_entry.work_entry_type_sick_leave', raise_if_not_found=False)
        return (kinds | sick).ids if sick else kinds.ids

    def _nc_validate_register(self, validated):
        """Confirming a payslip closes its days; cancelling it opens them again."""
        for slip in self:
            entries = slip._nc_work_entries()
            if validated:
                entries.filtered(lambda e: e.state == 'draft').write({'state': 'validated'})
            elif not self.search_count([('employee_id', '=', slip.employee_id.id), ('state', '=', 'done'),
                                        ('id', 'not in', self.ids), ('date_from', '<=', slip.date_to),
                                        ('date_to', '>=', slip.date_from)], limit=1):
                entries.filtered(lambda e: e.state == 'validated').write({'state': 'draft'})

    def action_nc_work_entries(self):
        """The calendar of the days of these payslips."""
        employees = self.employee_id
        first = min(self.mapped('date_from'), default=fields.Date.context_today(self))
        context = {'initial_date': fields.Date.to_string(first)}
        if len(employees) == 1:
            context['default_employee_id'] = employees.id
        return {'type': 'ir.actions.act_window', 'name': self.env._('Work times'), 'res_model': 'hr.work.entry',
                'view_mode': 'calendar,pivot,list,form' if len(employees) == 1 else 'pivot,calendar,list,form',
                'context': context,
                'domain': [('employee_id', 'in', employees.ids), ('date', '>=', first),
                           ('date', '<=', max(self.mapped('date_to'), default=first))]}

    # ------------------------------------------------------------------ part of a month
    def _nc_days(self):
        return [self.date_from + DAY * index for index in range((self.date_to - self.date_from).days + 1)]

    def _nc_version_on(self, day):
        return self.employee_id.sudo()._get_version(day)

    @api.model
    def _nc_in_contract(self, version, day):
        start, end = version.contract_date_start, version.contract_date_end
        return bool(version.active and start and start <= day and (not end or day <= end))

    @api.model
    def _nc_monthly_pay(self, version):
        """The fixed pay of a month: basic salary and allowances."""
        return (version.wage + version.nc_housing_allowance + version.nc_transport_allowance
                + version.nc_other_allowance)

    def _nc_part_month_amount(self):
        """What the month is worth less (or more) than a full month of this payslip's contract: days outside the
        contract, and days on which another version of the contract (another salary) was in force."""
        self.ensure_one()
        method, contract = self.company_id.nc_part_month, self.contract_id.sudo()
        if method == 'full' or not contract.contract_date_start:
            return 0.0
        days = self._nc_days()
        if method == 'working' and contract.resource_calendar_id:
            weekdays = {int(line.dayofweek) for line in contract.resource_calendar_id.attendance_ids}
            days = [day for day in days if day.weekday() in weekdays] or days
        by_version, full = defaultdict(int), self._nc_monthly_pay(contract)
        for day in days:
            version = self._nc_version_on(day)
            by_version[version if self._nc_in_contract(version, day) else version.browse()] += 1
        if set(by_version) == {contract}:
            return 0.0
        if method == 'thirty':
            # a day is one thirtieth: the days worked are paid, never more than the month
            month = self.company_id.nc_payroll_month_days or 30.0
            inside = sum(count for version, count in by_version.items() if version)
            scale = min(inside / month, 1.0) / inside if inside else 0.0
            paid = sum(count * scale * self._nc_monthly_pay(version)
                       for version, count in by_version.items() if version)
            if len(days) == inside:                         # the whole month was worked, whatever its length
                paid = sum(count * self._nc_monthly_pay(version) for version, count in by_version.items()) / inside
        else:
            paid = sum(count * self._nc_monthly_pay(version) for version, count in by_version.items() if version) \
                / len(days)
        return self.company_id.currency_id.round(paid - full)

    def _nc_benefit_functions(self, param):
        functions = super()._nc_benefit_functions(param)
        slip = self
        functions['part_month'] = lambda: slip._nc_part_month_amount()
        return functions

    # ------------------------------------------------------------------ leave validated after its month was confirmed
    def _nc_late_leave_rows(self):
        """What the confirmed months of the last year should have taken for leave, less what was taken. Rows with a
        difference only; the same month is never settled twice, whichever payslip did it."""
        self.ensure_one()
        if not self.company_id.nc_late_leave:
            return []
        self.env.cr.execute("SELECT id FROM hr_employee WHERE id = %s FOR UPDATE", [self.employee_id.id])
        Ledger = self.env['ncollection.payroll.late.leave'].sudo()
        used = self.env.cr.cache.setdefault('nc_payroll_late_params', {}).setdefault(self.id, [])
        rows, month_days = [], self.company_id.nc_payroll_month_days or 30.0
        for source in self.sudo().search([
                ('employee_id', '=', self.employee_id.id), ('company_id', '=', self.company_id.id),
                ('state', '=', 'done'), ('credit_note', '=', False), ('date_to', '<', self.date_from),
                ('date_from', '>=', self.date_from - relativedelta(months=12))]):
            settled = Ledger.search([('employee_id', '=', self.employee_id.id),
                                     ('company_id', '=', self.company_id.id),
                                     ('date_from', '=', source.date_from), ('payslip_id', '!=', self.id),
                                     ('payslip_id.state', '!=', 'cancel')])
            contract = source.contract_id.sudo()
            taken = {'unpaid': sum(source.input_line_ids.filtered(lambda i: i.code == 'UNPAID_DAYS').mapped('amount')),
                     'sick': sum(source.line_ids.filtered(lambda ln: ln.code == 'SICK').mapped('quantity'))}
            due = {'unpaid': source._nc_unpaid_days(source._nc_work_entries()),
                   'sick': source._nc_sick_unpaid_days(source._nc_plain_param(used))}
            value = {'unpaid': contract.wage / month_days, 'sick': self._nc_monthly_pay(contract) / month_days}
            for kind in ('unpaid', 'sick'):
                days = due[kind] - taken[kind] - sum(settled.filtered(lambda s, k=kind: s.kind == k).mapped('days'))
                if not float_is_zero(days, precision_digits=1):
                    rows.append({'payslip_id': self.id, 'source_payslip_id': source.id, 'date_from': source.date_from,
                                 'kind': kind, 'days': round(days, 2),
                                 'amount': self.company_id.currency_id.round(days * value[kind])})
        return rows


class HrLeave(models.Model):
    _inherit = 'hr.leave'

    def write(self, vals):
        """Time off that becomes (or stops being) valid after its month was confirmed: the person the company chose
        is told, on the payslip."""
        before = {leave.id: leave.state == 'validate' for leave in self} if 'state' in vals else {}
        result = super().write(vals)
        if before:
            changed = self.filtered(lambda lv: before[lv.id] != (lv.state == 'validate'))
            changed.sudo()._nc_tell_late_leave()
        return result

    def _nc_tell_late_leave(self):
        for leave in self.filtered(lambda lv: lv.holiday_status_id.unpaid or lv.holiday_status_id.nc_sick_leave):
            user = leave.employee_id.company_id.nc_late_leave_user_id
            if not user or not leave.request_date_from or not leave.request_date_to:
                continue
            slip = self.env['hr.payslip'].search([
                ('employee_id', '=', leave.employee_id.id), ('state', '=', 'done'),
                ('date_from', '<=', leave.request_date_to), ('date_to', '>=', leave.request_date_from)], limit=1)
            if slip and not slip.activity_ids.filtered(lambda a: a.user_id == user and a.res_id == slip.id):
                slip.activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id,
                    summary=self.env._('Leave changed after the payslip was confirmed'),
                    note=self.env._('%(leave)s, %(first)s to %(last)s. The next payslip settles the difference when '
                                    'late leave is on in the Payroll Settings.', leave=leave.holiday_status_id.name,
                                    first=leave.request_date_from, last=leave.request_date_to))
