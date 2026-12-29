# -*- coding: utf-8 -*-
"""What NCollection adds to the OCA payslip: inputs filled from real records, dated parameters, salary journal.

Input codes the standard structure reads (``inputs.<CODE>.amount``):
  LOAN / ADVANCE   unpaid installments of approved loans / advances due in the period (marked paid on confirmation)
  OVERTIME_HOURS / OVERTIME_NIGHT_HOURS / OVERTIME_REST_HOURS
                   validated overtime hours of the employee's attendances in the period (payroll_time.py)
  UNPAID_DAYS      days of validated time off of an UNPAID leave type inside the period
  SICK_DAYS        calendar days of validated time off of a type paid by sick-leave tiers
  EXTRA_HOURS / PREMIUM  what the work-day register adds to the pay (payroll_workdays.py)
  LATE_LEAVE       leave validated after its month was confirmed, settled now
  BONUS / DEDUCTION  running bonuses and deductions due in the period (adjustment.py)
They are refreshed on every Compute, so a figure on a payslip is always the one in the records.
"""
from datetime import datetime, time

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .payroll_time import OVERTIME_PARAM

# Internal marker for the module's own writes on a frozen payslip. It is an OBJECT: a client sends JSON over RPC and
# cannot produce it, so no context key a caller can type opens the freeze (security review HIGH 1).
NC_INTERNAL = object()

# What drives the money on a payslip. Frozen once its batch is submitted (the approver reviews these figures) or the
# payslip is confirmed / cancelled: a change needs the batch reset to draft (audited) and a new approval.
NC_FROZEN_FIELDS = frozenset({
    'line_ids', 'input_line_ids', 'worked_days_line_ids', 'contract_id', 'employee_id', 'struct_id', 'date_from',
    'date_to', 'company_id', 'journal_id', 'credit_note', 'payslip_run_id', 'nc_loan_line_ids',
    'nc_adjustment_line_ids',
})


# Set ONLY by the payroll actions themselves (confirm, cancel, compute, back to draft): a direct write of these by any
# client would confirm or cancel a salary without the approval, the posting, the reversal or the loan release
# (independent re-review HIGH).
NC_INTERNAL_ONLY_FIELDS = frozenset({'state', 'move_id', 'nc_reversal_move_id', 'refunded_id', 'number',
                                     'nc_payment_state', 'nc_paid_by_hand', 'nc_paid_on', 'nc_paid_by', 'paid',
                                     'nc_merged'})


def nc_internal(env):
    return env.context.get('nc_payroll_internal') is NC_INTERNAL


NC_INPUTS = {
    'LOAN': 'Loan installment', 'ADVANCE': 'Salary advance repayment',
    'OVERTIME_HOURS': 'Validated overtime hours', 'UNPAID_DAYS': 'Unpaid leave days',
    'OVERTIME_NIGHT_HOURS': 'Validated night overtime hours',
    'OVERTIME_REST_HOURS': 'Validated overtime hours on rest days', 'SICK_DAYS': 'Sick leave days',
    'BONUS': 'Bonuses', 'DEDUCTION': 'Deductions', 'EXTRA_HOURS': 'Extra hours (at their rate)',
    'PREMIUM': 'Premiums', 'LATE_LEAVE': 'Leave of earlier months',
}


def _nc_param_function(slip, country, used):
    """``payroll.param('CODE')`` inside a salary rule: the value in force at the payslip's end date, as a plain float.
    A closure, not an object: a rule sees no attribute to reach the payslip, its env or sudo (safe_eval blocks only
    dunder names). The parameters used are collected in ``used`` (a list held outside the rule context)."""
    Param = slip.env['ncollection.payroll.parameter']

    def param(code, country_code=None):
        record = Param._nc_get(country_code or country, code, slip.date_to)
        used.append(record.id)
        return float(record.value)
    return param


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_parameter_ids = fields.Many2many('ncollection.payroll.parameter', string='Parameters used', readonly=True,
                                        copy=False)
    nc_unverified_parameters = fields.Boolean(compute='_compute_nc_unverified', string='Unverified parameters')
    nc_reversal_move_id = fields.Many2one('account.move', string='Reversal entry', readonly=True, copy=False,
                                          help='Reversal of the salary entry (cancelled payslip).')
    nc_loan_line_ids = fields.One2many('ncollection.payroll.loan.line', 'payslip_id', string='Loan installments',
                                       readonly=True)
    nc_adjustment_line_ids = fields.One2many('ncollection.payroll.adjustment.line', 'payslip_id',
                                             string='Bonuses and deductions', readonly=True)

    @api.depends('nc_parameter_ids.verified')
    def _compute_nc_unverified(self):
        for slip in self:
            slip.nc_unverified_parameters = bool(slip.nc_parameter_ids.filtered(lambda p: not p.verified))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not (nc_internal(self.env) or self.env.is_superuser()) and (
                    set(vals) & (NC_INTERNAL_ONLY_FIELDS - {'state'}) or vals.get('state', 'draft') != 'draft'):
                raise AccessError(self.env._('A payslip is created as a draft; its state comes from its actions.'))
            self._nc_check_run_open(vals.get('payslip_run_id'))
            if not vals.get('journal_id'):
                company = self.env['res.company'].browse(vals.get('company_id')) if vals.get('company_id') \
                    else self.env.company
                if company.nc_payroll_journal_id:
                    vals['journal_id'] = company.nc_payroll_journal_id.id
        return super().create(vals_list)

    def write(self, vals):
        if not nc_internal(self.env):
            if NC_INTERNAL_ONLY_FIELDS & set(vals) and not self.env.is_superuser():
                raise AccessError(self.env._(
                    'The state and entry of a payslip are set by its Compute, Confirm and Cancel actions only.'))
            if NC_FROZEN_FIELDS & set(vals):
                self._nc_check_not_frozen()
            if vals.get('state') in ('draft', 'verify') and self.filtered(lambda s: s.state == 'done'):
                raise UserError(self.env._('A confirmed payslip goes back to draft only by being cancelled (its '
                                           'salary entry is reversed), never directly.'))
        if 'nc_parameter_ids' in vals and not self.env.su:
            raise AccessError(self.env._("The parameters used are recorded by the computation only."))
        if vals.get('payslip_run_id'):
            self._nc_check_run_open(vals['payslip_run_id'])
        return super().write(vals)

    def unlink(self):
        self._nc_check_not_frozen()
        return super().unlink()

    def _nc_frozen(self):
        # read as sudo: the batch's approval state decides the freeze whoever asks (an officer cannot read batches)
        return self.filtered(lambda s: s.state in ('done', 'cancel')
                             or s.sudo().payslip_run_id.nc_approval_state in ('submitted', 'approved'))

    def _nc_check_not_frozen(self):
        """Server-side four-eyes: the figures an approver saw cannot change afterwards, by any path (form, RPC,
        import). Only the module's own writes (NC_INTERNAL) pass."""
        frozen = self._nc_frozen()
        if frozen and not nc_internal(self.env):
            raise UserError(self.env._(
                'Payslip %s is submitted, approved or confirmed: its figures are frozen. A payroll manager resets the '
                'batch to draft (recorded), corrects it, and the batch is approved again.',
                ', '.join(frozen.mapped(lambda s: s.number or s.name))))

    def _nc_check_run_open(self, run_id):
        """A batch under review or approved is frozen: no payslip joins it (it would be confirmed unreviewed)."""
        run = self.env['hr.payslip.run'].browse(run_id) if run_id else self.env['hr.payslip.run']
        if run and run.nc_approval_state != 'draft':
            raise UserError(self.env._("The batch %s is submitted or approved; set it back to draft first.", run.name))

    # ------------------------------------------------------------------ parameters for the rules
    def get_payroll_dict(self, contracts):
        res = super().get_payroll_dict(contracts)
        country = (self.company_id.country_id.code or '').upper()
        used = self.env.cr.cache.setdefault('nc_payroll_params', {}).setdefault(self.id, [])
        used.clear()
        res['param'] = _nc_param_function(self, country, used)
        res['month_days'] = self.company_id.nc_payroll_month_days or 30.0
        res['day_hours'] = self.company_id.nc_payroll_day_hours or 8.0
        res.update(self._nc_time_rates(res['param']))
        return res

    def _nc_time_rates(self, param):
        """Multipliers and sick days as plain floats. A legal parameter is read (and so recorded as used) only when
        the payslip has such hours or days: a month without overtime never waits for an overtime rate."""
        company, country = self.company_id, self._nc_law_country()
        hours = {line.code: line.amount for line in self.input_line_ids}
        normal = company.nc_overtime_rate or 1.0
        rates = {'day': normal, 'night': company.nc_overtime_night_rate or normal,
                 'rest': company.nc_overtime_rest_rate or normal}
        used = {kind: hours.get(code) for kind, code in (
            ('day', 'OVERTIME_HOURS'), ('night', 'OVERTIME_NIGHT_HOURS'), ('rest', 'OVERTIME_REST_HOURS'))}
        if company.nc_overtime_source == 'law' and any(used.values()):
            rates = {kind: param(country + '_' + code) if used[kind] else rates[kind]
                     for kind, code in OVERTIME_PARAM.items()}
            if used['day'] or used['night']:      # the window decided how these hours were split
                param(country + '_OT_NIGHT_FROM'), param(country + '_OT_NIGHT_TO')
        return {'overtime_rate': rates['day'], 'overtime_night_rate': rates['night'],
                'overtime_rest_rate': rates['rest'],
                'sick_unpaid_days': self._nc_sick_unpaid_days(param) if hours.get('SICK_DAYS') else 0.0}

    def compute_sheet(self):
        # the contract's figures are HR administrator fields: an officer computes the payslips they may write, and the
        # rules (platform-written only) read the contract for them - of the payslip's own employee, never another one
        self.check_access('write')
        for slip in self:
            if slip.contract_id.sudo().employee_id != slip.employee_id and slip.contract_id:
                raise UserError(self.env._('The contract of this payslip belongs to another employee.'))
            if slip.state not in ('draft', 'verify'):
                raise UserError(self.env._("Only a draft payslip can be computed."))
            if slip.payslip_run_id.nc_approval_state in ('submitted', 'approved'):
                raise UserError(self.env._("The batch %s is submitted or approved; set it back to draft to recompute.",
                                           slip.payslip_run_id.name))
            slip.sudo()._nc_refresh_inputs()
        result = super(HrPayslip, self.sudo().with_context(nc_payroll_internal=NC_INTERNAL)).compute_sheet()
        for slip in self:
            used = (self.env.cr.cache.get('nc_payroll_params', {}).pop(slip.id, [])
                    + self.env.cr.cache.get('nc_payroll_late_params', {}).pop(slip.id, []))
            slip.sudo()._nc_share_worked_days()
            slip.sudo().nc_parameter_ids = [(6, 0, sorted(set(used)))]
        return result

    # ------------------------------------------------------------------ inputs from real records
    def _nc_period(self):
        return (datetime.combine(self.date_from, time.min), datetime.combine(self.date_to, time.max))

    def _nc_due_loan_lines(self):
        # serialise two payslips of the same employee computed at once: an installment is reserved by one only
        self.env.cr.execute("SELECT id FROM ncollection_payroll_loan_line WHERE employee_id = %s AND paid IS NOT TRUE "
                            "FOR UPDATE", [self.employee_id.id])
        return self.env['ncollection.payroll.loan.line'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('company_id', '=', self.company_id.id),
            ('loan_id.state', '=', 'approved'), ('paid', '=', False),
            ('date', '<=', self.date_to), '|', ('payslip_id', '=', False), ('payslip_id', '=', self.id)])

    def _nc_plain_param(self, used):
        return _nc_param_function(self, self._nc_law_country(), used)

    def _nc_unpaid_days(self, entries):
        """Days of validated unpaid time off in the period, and the hours the register pays under 100 %."""
        self.ensure_one()
        unpaid = self._nc_register(entries)[0]
        for leave in self.env['hr.leave'].sudo().search([
                ('employee_id', '=', self.employee_id.id), ('state', '=', 'validate'),
                ('holiday_status_id.unpaid', '=', True),
                ('request_date_from', '<=', self.date_to), ('request_date_to', '>=', self.date_from)]):
            first, last = max(leave.request_date_from, self.date_from), min(leave.request_date_to, self.date_to)
            total = (leave.request_date_to - leave.request_date_from).days + 1
            # the leave's own day count, pro rata to the part inside this period (weekends follow the leave's count)
            unpaid += leave.number_of_days * ((last - first).days + 1) / total if total else 0.0
        return round(unpaid, 2)

    def _nc_input_amounts(self):
        self.ensure_one()
        lines = self._nc_due_loan_lines()
        start, end = self._nc_period()
        attendances = self.env['hr.attendance'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('check_in', '>=', start), ('check_in', '<=', end)])
        entries = self._nc_work_entries(generate=True)
        _unpaid, extra, register_overtime, premium = self._nc_register(entries)
        late = self._nc_late_leave_rows()
        overtime = self._nc_overtime_split(attendances)
        overtime['day'] += register_overtime
        due = self._nc_due_adjustments()
        codes = set((self.struct_id or self.contract_id.struct_id).get_structure_with_parents().get_all_rules()
                    .mapped('code'))
        for kind, code in (('night', 'OVERTIME_NIGHT'), ('rest', 'OVERTIME_REST')):
            if code not in codes:       # a tenant's own structure without these rules: paid as before, never lost
                overtime['day'] += overtime[kind]
                overtime[kind] = 0.0
        amounts = {
            'LOAN': sum(lines.filtered(lambda ln: ln.kind == 'loan').mapped('amount')),
            'ADVANCE': sum(lines.filtered(lambda ln: ln.kind == 'advance').mapped('amount')),
            'OVERTIME_HOURS': overtime['day'],
            'OVERTIME_NIGHT_HOURS': overtime['night'],
            'OVERTIME_REST_HOURS': overtime['rest'],
            'UNPAID_DAYS': self._nc_unpaid_days(entries),
            'EXTRA_HOURS': extra,
            'PREMIUM': premium,
            'LATE_LEAVE': sum(row['amount'] for row in late),
            'SICK_DAYS': self._nc_sick_days_in_period(),
            'BONUS': sum(amount for adj, amount in due if adj.kind == 'bonus'),
            'DEDUCTION': sum(amount for adj, amount in due if adj.kind == 'deduction'),
        }
        for code, rule in (('BONUS', 'BONUS'), ('DEDUCTION', 'DEDUCTION'), ('SICK_DAYS', 'SICK'),
                           ('EXTRA_HOURS', 'EXTRA'), ('PREMIUM', 'PREMIUM'), ('LATE_LEAVE', 'LATE_LEAVE')):
            if amounts[code] and rule not in codes:
                raise UserError(self.env._(
                    'The salary structure of %(employee)s has no %(rule)s rule, so "%(what)s" would be lost. Add the '
                    'rule to the structure, or use a structure based on the NCollection base structure.',
                    employee=self.employee_id.name, rule=rule, what=self.env._(NC_INPUTS[code])))
        return amounts, lines, due, late

    def _nc_due_adjustments(self):
        """[(adjustment, amount)] due on this payslip. Row locks: two payslips of one employee computed at once
        cannot both take the same bonus or the last part of a deduction."""
        self.env.cr.execute("SELECT id FROM ncollection_payroll_adjustment WHERE employee_id = %s AND state = "
                            "'running' FOR UPDATE", [self.employee_id.id])
        running = self.env['ncollection.payroll.adjustment'].sudo().search([
            ('employee_id', '=', self.employee_id.id), ('company_id', '=', self.company_id.id),
            ('state', '=', 'running'), ('date_start', '<=', self.date_to)], order='id')
        return [(adj, amount) for adj in running if (amount := adj._nc_due_amount(self)) > 0]

    def _nc_refresh_inputs(self):
        self.ensure_one()
        if not self.contract_id:
            return
        amounts, lines, due, late = self._nc_input_amounts()
        Input = self.env['hr.payslip.input']
        for code, amount in amounts.items():
            line = self.input_line_ids.filtered(lambda i, c=code: i.code == c)
            if line:
                line.amount = amount
            elif amount:
                Input.create({'payslip_id': self.id, 'code': code, 'name': self.env._(NC_INPUTS[code]),
                              'amount': amount, 'contract_id': self.contract_id.id})
        # reserve the installments for this payslip (released if it is cancelled)
        self.env['ncollection.payroll.loan.line'].sudo().search(
            [('payslip_id', '=', self.id), ('paid', '=', False)]).write({'payslip_id': False})
        lines.write({'payslip_id': self.id})
        AdjustmentLine = self.env['ncollection.payroll.adjustment.line'].sudo()
        AdjustmentLine.search([('payslip_id', '=', self.id), ('applied', '=', False)]).unlink()
        AdjustmentLine.create([{'adjustment_id': adj.id, 'payslip_id': self.id, 'amount': amount}
                               for adj, amount in due])
        LateLeave = self.env['ncollection.payroll.late.leave'].sudo()
        LateLeave.search([('payslip_id', '=', self.id)]).unlink()
        LateLeave.create(late)
        self._nc_build_worked_days()

    # ------------------------------------------------------------------ confirmation / cancellation
    def action_payslip_done(self):
        if not self.env.user.has_group('payroll.group_payroll_manager') and not self.env.su:
            raise AccessError(self.env._("Only a payroll manager confirms payslips."))
        # where the company asks for a second person: only through an approved batch (superuser scripts excepted)
        if self.filtered(lambda s: not s.payslip_run_id and s.company_id.nc_payroll_second_approver) \
                and not self.env.is_superuser():
            raise UserError(self.env._('Put the payslip in a batch: a salary is confirmed only once a second payroll '
                                       'manager has approved its batch.'))
        run = self.mapped('payslip_run_id').filtered(
            lambda r: r.nc_approval_state == 'submitted' or r.nc_approval_state != 'approved' and r.nc_second_approver)
        if run:
            raise UserError(self.env._("The batch %s is not approved yet.", ', '.join(run.mapped('name'))))
        # a batch's slips were checked when the batch was approved; any other slip is checked here.
        # (no context switch: a client could send one over RPC)
        alone = self.filtered(lambda s: s.payslip_run_id.nc_approval_state != 'approved')
        alone.nc_parameter_ids._nc_require_verified()
        if alone.company_id.filtered('nc_merged_entry') and not self.env.is_superuser():
            raise UserError(self.env._('This company books one salary entry per batch, without names: confirm the '
                                       'payslip from its batch.'))
        for slip in self:   # OCA action_payslip_done is not multi-record safe (reads a field of self)
            super(HrPayslip, slip.with_context(nc_payroll_internal=NC_INTERNAL)).action_payslip_done()
        self._nc_validate_register(True)
        result = True
        lines = self.env['ncollection.payroll.loan.line'].sudo().search([('payslip_id', 'in', self.ids)])
        lines.write({'paid': True})
        for loan in lines.loan_id.filtered(lambda ln: ln.balance <= 0.0001):
            loan.state = 'repaid'
        applied = self.env['ncollection.payroll.adjustment.line'].sudo().search([('payslip_id', 'in', self.ids)])
        applied.write({'applied': True})
        for adj in applied.adjustment_id.filtered(lambda a: a.state == 'running' and a.duration != 'unlimited'):
            if adj.currency_id.is_zero(adj.remaining_amount):
                adj.state = 'done'
        self._nc_plan_mail()
        return result

    def _nc_salary_payable_lines(self):
        """The open net-salary lines of the posted entries: reconcilable payable lines with a partner."""
        return self.move_id.filtered(lambda m: m.state == 'posted').line_ids.filtered(
            lambda ln: ln.account_id.account_type == 'liability_payable' and ln.partner_id and ln.credit > 0)

    @api.depends_context('nc_payroll_internal')
    def _compute_allow_cancel_payslips(self):
        """Our Cancel is the audited correction (manager-only, reverses, never deletes): it works on every tenant, not
        only where OCA's 'Allow Canceling Payslips' was switched on (off by default: Cancel then always failed)."""
        super()._compute_allow_cancel_payslips()
        if nc_internal(self.env):
            for slip in self:
                slip.allow_cancel_payslips = True

    def action_payslip_draft(self):
        """Back to draft: a payroll manager, from a CANCELLED payslip only (a confirmed one is cancelled first, which
        reverses its entry), and never inside a submitted / approved batch."""
        if not self.env.user.has_group('payroll.group_payroll_manager') and not self.env.is_superuser():
            raise AccessError(self.env._('Only a payroll manager sets a payslip back to draft.'))
        if self.filtered(lambda s: s.state == 'done'):
            raise UserError(self.env._('A confirmed payslip goes back to draft only by being cancelled (its '
                                       'salary entry is reversed), never directly.'))
        if self.filtered(lambda s: s.sudo().payslip_run_id.nc_approval_state in ('submitted', 'approved')):
            raise UserError(self.env._('The batch is submitted or approved: a payroll manager resets it first.'))
        return super(HrPayslip, self.with_context(nc_payroll_internal=NC_INTERNAL)).action_payslip_draft()

    def refund_sheet(self):
        """OCA's refund confirms a copy OUTSIDE any batch, i.e. without the second approver. The correction of a
        confirmed salary is Cancel (an audited reversal of the posted entry) and a new payslip through a batch."""
        raise UserError(self.env._('Use Cancel to correct a confirmed payslip: its salary entry is reversed and '
                                   'recorded; then pay the right amount through a new approved batch.'))

    def action_payslip_cancel(self):
        """Cancel = an audited CORRECTION by a payroll manager (security review HIGH 2).

        Never deletes a posted salary entry (OCA unlinks it unless the journal is hash-locked): it is REVERSED, on the
        first date the lock dates allow, and the reversal stays linked (nc_reversal_move_id). Refused while the salary
        is paid: unreconcile the payment first, as for any paid document."""
        if not self.env.user.has_group('payroll.group_payroll_manager') and not self.env.is_superuser():
            raise AccessError(self.env._('Only a payroll manager cancels a payslip.'))
        marked = self.filtered('nc_paid_by_hand')
        if marked:
            raise UserError(self.env._('Payslip %s is marked as paid. Remove the mark before cancelling it.',
                                       ', '.join(marked.mapped(lambda s: s.number or s.name))))
        posted = self.filtered(lambda s: s.move_id.state == 'posted')
        together = self.search([('move_id', 'in', posted.filtered('nc_merged').move_id.ids),
                                ('id', 'not in', self.ids)])
        if together:
            raise UserError(self.env._('The salaries of this batch are booked in one entry: cancel the payslips of '
                                       'the whole batch, from the batch.'))
        for move in posted.move_id:
            slips = posted.filtered(lambda s, m=move: s.move_id == m)
            if slips._nc_salary_payable_lines().filtered(lambda ln: ln.matched_debit_ids):
                raise UserError(self.env._(
                    'Payslip %s is already paid. Unreconcile its payment before cancelling it.',
                    ', '.join(slips.mapped(lambda s: s.number or s.name))))
            reversal_date = move._get_accounting_date(move.date, False)   # the lock dates decide, not the user
            reversal = move._reverse_moves(
                [{'ref': self.env._('Reversal of %s', move.name), 'date': reversal_date}], cancel=True)
            slips.with_context(nc_payroll_internal=NC_INTERNAL).write(     # OCA's cancel then has nothing to delete
                {'move_id': False, 'nc_reversal_move_id': reversal.id, 'nc_merged': False})
            for slip in slips:
                slip.message_post(body=self.env._(
                    'Salary entry %(move)s reversed by %(rev)s on %(date)s by %(user)s.', move=move.name,
                    rev=reversal.name, date=reversal_date, user=self.env.user.name))
        result = super(HrPayslip, self.with_context(nc_payroll_internal=NC_INTERNAL)).action_payslip_cancel()
        lines = self.env['ncollection.payroll.loan.line'].sudo().search([('payslip_id', 'in', self.ids)])
        lines.loan_id.filtered(lambda ln: ln.state == 'repaid').write({'state': 'approved'})
        lines.write({'paid': False, 'payslip_id': False})
        # what the payslip took is due again: a record completed by it runs again
        taken = self.env['ncollection.payroll.adjustment.line'].sudo().search([('payslip_id', 'in', self.ids)])
        reopened = taken.filtered('applied').adjustment_id.filtered(
            lambda a: a.state == 'done' and a.duration != 'unlimited' and a.currency_id.is_zero(a.remaining_amount))
        taken.unlink()
        reopened.write({'state': 'running'})
        self.env['ncollection.payroll.late.leave'].sudo().search([('payslip_id', 'in', self.ids)]).unlink()
        self._nc_validate_register(False)
        self.sudo().filtered(lambda s: s.nc_send_state in ('queued', 'on_payment')).nc_send_state = False
        return result
