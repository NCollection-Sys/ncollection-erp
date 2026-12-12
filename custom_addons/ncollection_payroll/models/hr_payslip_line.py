from odoo import models


class HrPayslipLine(models.Model):
    _inherit = 'hr.payslip.line'

    def _get_partner_id(self, credit_account):
        """OCA gives a line on a Payable account the contribution register's partner, and NO partner when the rule
        has no register - so a net salary booked on a Payable account could not be paid with Odoo's Register Payment
        (it only pays receivable / payable lines that carry a partner). Such a line owes the employee: use the
        employee's contact, exactly as OCA does for a current-liability net salary."""
        partner = super()._get_partner_id(credit_account)
        account = self.salary_rule_id.account_credit if credit_account else self.salary_rule_id.account_debit
        if not partner and account.account_type == 'liability_payable' and not self.salary_rule_id.register_id:
            employee = self.slip_id.employee_id
            partner = employee.work_contact_id.id or employee.primary_bank_account_id.partner_id.id or False
        return partner
