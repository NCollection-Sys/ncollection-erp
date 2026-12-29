# -*- coding: utf-8 -*-
"""Payslips by e-mail: each employee receives their own PDF, when the payslip is confirmed or paid, or on demand.
The PDFs are made by a scheduled job, a few at a time, so confirming a large batch never waits for them."""
import base64
import logging

from odoo import api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_payslip_send = fields.Selection(
        [('never', 'Only when someone asks'), ('confirmed', 'When confirmed'), ('paid', 'When paid')],
        string='Send payslips to employees', default='never', required=True)
    nc_payslip_send_to = fields.Selection([('work', 'Work e-mail'), ('private', 'Private e-mail')],
                                          string='Send to', default='work', required=True)


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    nc_send_state = fields.Selection([('on_payment', 'When paid'), ('queued', 'Waiting to be sent'), ('sent', 'Sent'),
                                      ('no_address', 'No address'), ('failed', 'Not sent: error')],
                                     string='E-mail', readonly=True, copy=False)
    nc_sent_on = fields.Datetime('Sent on', readonly=True, copy=False)

    def _nc_send_address(self):
        """The address the company chose; the other one when it is empty."""
        employee = self.employee_id.sudo()
        work = employee.work_email or employee.work_contact_id.email
        private = employee.private_email
        return (private or work) if self.company_id.sudo().nc_payslip_send_to == 'private' else (work or private)

    def action_nc_send(self):
        """Put the payslips in the queue: each employee gets their own payslip, nobody else's."""
        if not self.env.user.has_group('payroll.group_payroll_user') and not self.env.su:
            raise AccessError(self.env._('Payslips are sent by payroll officers and managers.'))
        self.check_access('write')
        self.filtered(lambda s: s.state == 'done')._nc_queue_mail()

    def _nc_queue_mail(self):
        slips = self.sudo()
        for slip in slips:
            slip.nc_send_state = 'queued' if slip._nc_send_address() else 'no_address'
        if slips.filtered(lambda s: s.nc_send_state == 'queued'):
            self.env.ref('ncollection_payroll.cron_send_payslips').sudo()._trigger()

    def _nc_plan_mail(self):
        """At confirmation: send now, or once the salary is paid. Older payslips are never sent by themselves when a
        company turns this on."""
        for slip in self.filtered(lambda s: s.state == 'done'):
            choice = slip.company_id.sudo().nc_payslip_send
            if choice == 'confirmed':
                slip._nc_queue_mail()
            elif choice == 'paid':
                slip.sudo().nc_send_state = 'on_payment'

    def _nc_send_now(self):
        self.ensure_one()
        template = self.env.ref('ncollection_payroll.mail_template_payslip')
        address = self._nc_send_address()
        if self.state != 'done' or not address:
            self.nc_send_state = 'no_address' if self.state == 'done' else False
            return
        pdf = self.env['ir.actions.report']._render_qweb_pdf('payroll.action_report_payslip', self.ids)[0]
        attachment = self.env['ir.attachment'].create({
            'name': '%s.pdf' % (self.number or self.name).replace('/', '-'), 'res_model': 'hr.payslip',
            'res_id': self.id, 'mimetype': 'application/pdf', 'datas': base64.b64encode(pdf)})
        # one address, and no follower of the payslip: a salary goes to its employee only
        template.with_context(lang=self._nc_print_lang()).send_mail(self.id, email_values={
            'email_to': address, 'email_cc': False, 'recipient_ids': [], 'attachment_ids': [(4, attachment.id)]})
        self.write({'nc_send_state': 'sent', 'nc_sent_on': fields.Datetime.now()})

    @api.model
    def _cron_nc_send_payslips(self, limit=20):
        domain = ['|', ('nc_send_state', '=', 'queued'), '&', ('nc_send_state', '=', 'on_payment'),
                  ('nc_payment_state', '=', 'paid')]
        waiting = self.search(domain, limit=limit, order='id')
        for slip in waiting:
            try:
                with self.env.cr.savepoint():
                    slip.with_company(slip.company_id)._nc_send_now()
            except Exception:  # noqa: BLE001 - one payslip that cannot be printed never holds back the others
                _logger.exception("Payslip %s could not be sent", slip.id)
                slip.nc_send_state = 'failed'
            self.env['ir.cron']._commit_progress(1, remaining=self.search_count(domain))


class HrPayslipRun(models.Model):
    _inherit = 'hr.payslip.run'

    def action_nc_send(self):
        self.slip_ids.action_nc_send()
