# -*- coding: utf-8 -*-
"""Batch approval (four eyes): a batch is computed, submitted, then approved by a payroll MANAGER who is not the
submitter; only then can its payslips be confirmed (which posts the salary entry through OCA payroll_account).
Approval is refused while any payslip of the batch used an unverified payroll parameter."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    _NC_PROTECTED = ('nc_approval_state', 'nc_submitted_by', 'nc_approved_by')

    nc_approval_state = fields.Selection([('draft', 'Not submitted'), ('submitted', 'Waiting approval'),
                                          ('approved', 'Approved')], default='draft', required=True,
                                         string='Approval', readonly=True, copy=False, tracking=True)
    nc_submitted_by = fields.Many2one('res.users', string='Submitted By', readonly=True, copy=False, tracking=True)
    nc_approved_by = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False, tracking=True)
    nc_total_net = fields.Float(compute='_compute_nc_totals', string='Total net')
    nc_total_gross = fields.Float(compute='_compute_nc_totals', string='Total gross')

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_refuse_protected(vals_list)
        return super().create(vals_list)

    def write(self, vals):
        self._nc_refuse_protected([vals])
        return super().write(vals)

    def _nc_refuse_protected(self, vals_list):
        """The approval fields are set by the approval actions only (readonly is a view hint, not a control)."""
        if not self.env.su and any(set(self._NC_PROTECTED) & set(vals) for vals in vals_list):
            raise AccessError(self.env._("The approval of a batch is set by its Submit and Approve actions only."))

    def _compute_nc_totals(self):
        for run in self:
            lines = run.slip_ids.line_ids
            run.nc_total_net = sum(lines.filtered(lambda ln: ln.code == 'NET').mapped('total'))
            run.nc_total_gross = sum(lines.filtered(lambda ln: ln.code == 'GROSS').mapped('total'))

    def action_nc_submit(self):
        for run in self:
            if not run.slip_ids:
                raise UserError(self.env._("Generate the payslips first."))
            # EVERY open slip is recomputed: the approver sees what the rules give, never a figure typed before submit
            run.slip_ids.filtered(lambda s: s.state in ('draft', 'verify')).compute_sheet()
            run.sudo().write({'nc_approval_state': 'submitted', 'nc_submitted_by': self.env.uid})

    def action_nc_approve(self):
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager approves a payroll batch."))
        for run in self:
            if run.nc_approval_state != 'submitted':
                raise UserError(self.env._("Submit the batch before approving it."))
            if run.nc_submitted_by == self.env.user and not self.env.su:
                raise AccessError(self.env._("The person who submitted a batch cannot approve it."))
            unverified = run.slip_ids.nc_parameter_ids.filtered(lambda p: not p.verified)
            if unverified:
                raise UserError(self.env._(
                    "These payroll parameters were not verified against the official text: %s",
                    ', '.join(sorted(set(unverified.mapped('code'))))))
            run.sudo().write({'nc_approval_state': 'approved', 'nc_approved_by': self.env.uid})

    def action_nc_confirm_payslips(self):
        for run in self:
            if run.nc_approval_state != 'approved':
                raise UserError(self.env._("Approve the batch first."))
            # one by one: OCA action_payslip_done is not multi-record safe
            for slip in run.slip_ids.filtered(lambda s: s.state in ('draft', 'verify')):
                slip.with_context(without_compute_sheet=True).action_payslip_done()   # the approved figures
        return self.close_payslip_run()

    def action_nc_register_payment(self):
        """Pay the confirmed batch with Odoo's own Register Payment on the open net-salary lines (reconciled by
        Odoo's reconcile()). Needs the NET rule's credit account to be a reconcilable Payable account."""
        self.ensure_one()
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._('Only a payroll manager pays a payroll batch.'))
        lines = self.slip_ids.filtered(lambda s: s.state == 'done')._nc_salary_payable_lines().filtered(
            lambda ln: not ln.reconciled)
        if not lines:
            raise UserError(self.env._(
                'Nothing to pay: no confirmed payslip has an open net salary on a Payable account. '
                'Set the NET rule credit account to a reconcilable Payable account (e.g. Salaries payable).'))
        return lines.action_register_payment()

    def unlink(self):
        """A batch that was submitted, or holds confirmed / cancelled payslips, is part of the payroll record: deleting
        it would erase its approval history and unfreeze its payslips."""
        if self.filtered(lambda r: r.nc_approval_state != 'draft'
                         or r.slip_ids.filtered(lambda s: s.state in ('done', 'cancel'))):
            raise UserError(self.env._('A submitted or approved batch, or one with confirmed or cancelled payslips, '
                                       'is kept: reset it to draft instead, or cancel its payslips.'))
        return super().unlink()

    def draft_payslip_run(self):
        """Reset for a correction: a payroll MANAGER only, never once a payslip is confirmed (cancel it: its entry is
        reversed), and RECORDED - who submitted and approved stays in the chatter (the fields are tracked too), so
        the history of the earlier approval is never erased. The corrected batch needs a new approval."""
        if not self.env.user.has_group('payroll.group_payroll_manager') and not self.env.is_superuser():
            raise AccessError(self.env._('Only a payroll manager sets a payroll batch back to draft.'))
        for run in self:
            if run.slip_ids.filtered(lambda s: s.state == 'done'):
                raise UserError(self.env._('Batch %s has confirmed payslips: cancel them first (their salary entries '
                                           'are reversed).', run.name))
            if run.nc_approval_state != 'draft':
                run.message_post(body=self.env._(
                    'Approval reset to draft by %(user)s. Before: %(state)s, submitted by %(sub)s, '
                    'approved by %(app)s.',
                    user=self.env.user.name, state=run.nc_approval_state, sub=run.nc_submitted_by.name or '-',
                    app=run.nc_approved_by.name or '-'))
        self.sudo().write({'nc_approval_state': 'draft', 'nc_submitted_by': False, 'nc_approved_by': False})
        return super().draft_payslip_run()
