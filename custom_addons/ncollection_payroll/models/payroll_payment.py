# -*- coding: utf-8 -*-
"""Paying salaries: payment state of a payslip, Register Payment, the "paid" mark, and the bank file.

The state is never typed. It is read from the salary entry: the net salary on a reconcilable Payable account is open,
partly settled or settled by Odoo's own payments. Only where the net salary is booked on an account Odoo cannot
reconcile may a payroll manager mark the payslip as paid, and that mark carries who and when."""
import base64
import csv
import io

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .hr_payslip import NC_INTERNAL

PAYMENT_STATES = [('not_paid', 'Not paid'), ('partial', 'Partly paid'), ('paid', 'Paid')]


def check_manager(env, message):
    if not env.user.has_group('payroll.group_payroll_manager') and not env.su:
        raise AccessError(message)


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_payment_state = fields.Selection(PAYMENT_STATES, string='Payment', compute='_compute_nc_payment_state',
                                        store=True, copy=False)
    nc_paid_by_hand = fields.Boolean('Marked as paid', readonly=True, copy=False, tracking=True)
    nc_paid_on = fields.Date('Paid on', readonly=True, copy=False)
    nc_paid_by = fields.Many2one('res.users', 'Marked as paid by', readonly=True, copy=False)

    @api.depends('state', 'nc_paid_by_hand', 'move_id.state', 'move_id.line_ids.amount_residual',
                 'line_ids.total')
    def _compute_nc_payment_state(self):
        for slip in self:
            if slip.state != 'done':
                slip.nc_payment_state = False
                continue
            lines = slip._nc_salary_payable_lines()
            currency = slip.company_id.currency_id
            residual = abs(sum(lines.mapped('amount_residual')))
            if (slip.nc_paid_by_hand or (slip.line_ids and currency.is_zero(slip._nc_net()))
                    or (lines and currency.is_zero(residual))):
                slip.nc_payment_state = 'paid'
            elif lines and currency.compare_amounts(residual, sum(lines.mapped('credit'))) < 0:
                slip.nc_payment_state = 'partial'
            else:
                slip.nc_payment_state = 'not_paid'

    def _nc_net(self):
        self.ensure_one()
        return sum(self.line_ids.filtered(lambda ln: ln.code == 'NET').mapped('total'))

    def action_nc_register_payment(self):
        """Odoo's own Register Payment on the open net salaries of these confirmed payslips."""
        check_manager(self.env, self.env._('Only a payroll manager pays salaries.'))
        lines = self.filtered(lambda s: s.state == 'done')._nc_salary_payable_lines().filtered(
            lambda ln: not ln.reconciled)
        if not lines:
            raise UserError(self.env._(
                'Nothing to pay: no confirmed payslip has an open net salary on a Payable account. '
                'Set the NET rule credit account to a reconcilable Payable account (e.g. Salaries payable).'))
        return lines.action_register_payment()

    def action_nc_mark_paid(self):
        check_manager(self.env, self.env._('Only a payroll manager marks a salary as paid.'))
        for slip in self.filtered(lambda s: s.nc_payment_state != 'paid'):
            name = slip.number or slip.name
            if slip.state != 'done':
                raise UserError(self.env._('Payslip %s is not confirmed yet.', name))
            if slip._nc_salary_payable_lines():
                raise UserError(self.env._('Payslip %s has an open salary payable: use Pay, so the payment is in the '
                                           'accounts too.', name))
            slip.with_context(nc_payroll_internal=NC_INTERNAL).write(
                {'nc_paid_by_hand': True, 'nc_paid_on': fields.Date.context_today(self), 'nc_paid_by': self.env.uid})

    def action_nc_unmark_paid(self):
        check_manager(self.env, self.env._('Only a payroll manager removes the paid mark.'))
        self.filtered('nc_paid_by_hand').with_context(nc_payroll_internal=NC_INTERNAL).write(
            {'nc_paid_by_hand': False, 'nc_paid_on': False, 'nc_paid_by': False})

    def action_nc_payment_file(self):
        check_manager(self.env, self.env._('Only a payroll manager makes a salary payment file.'))
        return self.env['ncollection.payroll.payment.file']._nc_open(self)

    def _nc_bank_split(self):
        """[(bank account, amount)] of the net salary: the employee's own distribution over several accounts (fixed
        amounts first, then percentages of the rest), else everything on the primary account."""
        self.ensure_one()
        employee, currency, net = self.employee_id, self.company_id.currency_id, self._nc_net()
        accounts = employee.bank_account_ids
        if len(accounts) < 2 or not employee.salary_distribution:
            return [(employee.primary_bank_account_id, currency.round(net))] if accounts else []
        rest, result, shares = net, [], []
        for account in accounts:
            amount, is_percentage = employee.get_bank_account_salary_allocation(account.id)
            if is_percentage:
                shares.append((account, amount))
            else:
                part = currency.round(min(amount, max(rest, 0.0)))
                rest -= part
                result.append((account, part))
        base = rest
        for index, (account, percentage) in enumerate(shares):
            part = currency.round(rest if index == len(shares) - 1 else min(base * percentage / 100.0, rest))
            rest -= part
            result.append((account, part))
        if not currency.is_zero(rest):                  # fixed amounts only, less than the salary
            result.append((employee.primary_bank_account_id, currency.round(rest)))
        return [(account, amount) for account, amount in result if not currency.is_zero(amount)]


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    nc_payment_state = fields.Selection(PAYMENT_STATES, string='Payment', compute='_compute_nc_payment_state')

    @api.depends('slip_ids.nc_payment_state')
    def _compute_nc_payment_state(self):
        for run in self:
            states = set(run.slip_ids.filtered(lambda s: s.state == 'done').mapped('nc_payment_state'))
            run.nc_payment_state = False if not states else states.pop() if len(states) == 1 else 'partial'

    def action_nc_register_payment(self):
        self.ensure_one()
        return self.slip_ids.action_nc_register_payment()

    def action_nc_mark_paid(self):
        self.slip_ids.filtered(lambda s: s.state == 'done').action_nc_mark_paid()

    def action_nc_payment_file(self):
        self.ensure_one()
        return self.slip_ids.filtered(lambda s: s.state == 'done').action_nc_payment_file()


class PayrollPaymentFile(models.TransientModel):
    _name = 'ncollection.payroll.payment.file'
    _description = 'Salary payment file for the bank'

    slip_ids = fields.Many2many('hr.payslip', string='Payslips', readonly=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True)
    file_format = fields.Selection([('csv', 'Bank list (CSV)')], string='Format', required=True, default='csv')
    only_unpaid = fields.Boolean('Unpaid salaries only', default=True)
    payment_date = fields.Date(required=True, default=fields.Date.context_today)
    file_data = fields.Binary('File', readonly=True, attachment=False)
    file_name = fields.Char(readonly=True)

    @api.model
    def _nc_open(self, slips):
        if not slips or slips.filtered(lambda s: s.state != 'done'):
            raise UserError(self.env._('Confirm the payslips first: a payment file holds approved, posted salaries '
                                       'only.'))
        if len(slips.company_id) != 1:
            raise UserError(self.env._('Make one payment file per company.'))
        wizard = self.create({'slip_ids': [(6, 0, slips.ids)], 'company_id': slips.company_id.id,
                              'file_format': self._nc_default_format(slips.company_id)})
        return wizard._nc_reopen()

    @api.model
    def _nc_default_format(self, company):
        return 'csv'

    def _nc_reopen(self):
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.env._('Salary Payment File')}

    def _nc_payable_slips(self):
        slips = self.slip_ids.filtered(lambda s: s.state == 'done')
        if self.only_unpaid:
            slips = slips.filtered(lambda s: s.nc_payment_state != 'paid')
        if not slips:
            raise UserError(self.env._('All these salaries are already paid. Untick "Unpaid salaries only" to make '
                                       'the file anyway.'))
        return slips.sorted(lambda s: (s.employee_id.name or '', s.id))

    def _nc_problems(self, slips):
        """Everything that would make the bank refuse the file, all at once: never a file with somebody missing."""
        problems = []
        for slip in slips:
            name = slip.employee_id.name
            if slip.nc_payment_state == 'partial':
                problems.append(self.env._('%s: the salary is partly paid already; pay the rest by hand.', name))
            if slip._nc_net() <= 0:
                problems.append(self.env._('%s: the net salary is not positive.', name))
                continue
            split = slip._nc_bank_split()
            if not split:
                problems.append(self.env._('%s: no bank account on the employee.', name))
            for account in {account for account, amount in split if not account.allow_out_payment}:
                problems.append(self.env._('%(name)s: the bank account %(account)s is not trusted for payments.',
                                           name=name, account=account.acc_number))
        return problems

    def action_generate(self):
        self.ensure_one()
        check_manager(self.env, self.env._('Only a payroll manager makes a salary payment file.'))
        slips = self._nc_payable_slips()
        problems = self._nc_problems(slips)
        if problems:
            raise UserError(self.env._('The file was not made. Correct this first:') + '\n- ' + '\n- '.join(problems))
        name, content = getattr(self, '_nc_build_%s' % self.file_format)(slips)
        self.write({'file_name': name, 'file_data': base64.b64encode(content)})
        label = dict(self._fields['file_format']._description_selection(self.env))[self.file_format]
        total = sum(slip._nc_net() for slip in slips)
        for run in slips.payslip_run_id:
            run.message_post(body=self.env._(
                'Payment file made: %(format)s, %(name)s, %(count)s employees, total %(total)s.', format=label,
                name=name, count=len(slips), total=self.company_id.currency_id.format(total)))
        return self._nc_reopen()

    @api.model
    def _nc_cell(self, value):
        """A text starting with a formula character would run when the file is opened in a spreadsheet."""
        text = str(value or '').strip()
        return "'" + text if text[:1] in ('=', '+', '-', '@', '\t') else text

    def _nc_build_csv(self, slips):
        out = io.StringIO()
        writer = csv.writer(out, lineterminator='\r\n')
        writer.writerow([self.env._('Payslip'), self.env._('Employee'), self.env._('Identification No'),
                         self.env._('Account holder'), self.env._('Account number'), self.env._('Bank'),
                         self.env._('BIC / SWIFT'), self.env._('Amount'), self.env._('Currency'),
                         self.env._('Payment date'), self.env._('Description')])
        currency = self.company_id.currency_id
        for slip in slips:
            employee = slip.employee_id
            for account, amount in slip._nc_bank_split():
                writer.writerow([self._nc_cell(cell) for cell in (
                    slip.number, employee.name, employee.identification_id,
                    account.acc_holder_name or account.partner_id.name, account.sanitized_acc_number,
                    account.bank_id.name, account.bank_id.bic, '%.*f' % (currency.decimal_places, amount),
                    currency.name, self.payment_date, slip.name)])
        return 'salaries_%s.csv' % self.payment_date, out.getvalue().encode('utf-8-sig')
