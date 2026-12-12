# -*- coding: utf-8 -*-
"""Batch approval (four eyes): a batch is computed, submitted, then approved by a payroll MANAGER who is not the
submitter; only then can its payslips be confirmed (which posts the salary entry through OCA payroll_account).
Approval is refused while any payslip of the batch used an unverified payroll parameter."""
from odoo import fields, models
from odoo.exceptions import AccessError, UserError


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    nc_approval_state = fields.Selection([('draft', 'Not submitted'), ('submitted', 'Waiting approval'),
                                          ('approved', 'Approved')], default='draft', required=True,
                                         string='Approval', readonly=True, copy=False)
    nc_submitted_by = fields.Many2one('res.users', string='Submitted By', readonly=True, copy=False)
    nc_approved_by = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    nc_total_net = fields.Float(compute='_compute_nc_totals', string='Total net')
    nc_total_gross = fields.Float(compute='_compute_nc_totals', string='Total gross')

    def _compute_nc_totals(self):
        for run in self:
            lines = run.slip_ids.line_ids
            run.nc_total_net = sum(lines.filtered(lambda ln: ln.code == 'NET').mapped('total'))
            run.nc_total_gross = sum(lines.filtered(lambda ln: ln.code == 'GROSS').mapped('total'))

    def action_nc_submit(self):
        for run in self:
            if not run.slip_ids:
                raise UserError(self.env._("Generate the payslips first."))
            run.slip_ids.filtered(lambda s: s.state == 'draft').compute_sheet()
            run.write({'nc_approval_state': 'submitted', 'nc_submitted_by': self.env.uid})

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
            run.write({'nc_approval_state': 'approved', 'nc_approved_by': self.env.uid})

    def action_nc_confirm_payslips(self):
        for run in self:
            if run.nc_approval_state != 'approved':
                raise UserError(self.env._("Approve the batch first."))
            # one by one, so the four-eyes context reaches each slip
            for slip in run.slip_ids.filtered(lambda s: s.state in ('draft', 'verify')):
                slip.with_context(nc_batch_approved=True).action_payslip_done()
        return self.close_payslip_run()

    def draft_payslip_run(self):
        self.write({'nc_approval_state': 'draft', 'nc_submitted_by': False, 'nc_approved_by': False})
        return super().draft_payslip_run()
