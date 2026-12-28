# -*- coding: utf-8 -*-
"""UAE Wages Protection System: the Salary Information File (.SIF) an employer uploads to its bank.

Layout, from the published guides of two agent banks (Emirates Islamic "Salary WPS File Creation Guide" and Dubai
Islamic Bank "WPS file format reference guide"), comma separated, no header:
  EDR, employee id, agent routing code, IBAN, start, end, days in period, fixed pay, variable pay, days without pay
  EVP, employee id, agent routing code, housing, conveyance, medical, annual passage, overtime, other, leave encashment
       (only after an EDR whose variable pay is not zero; the seven amounts add up to it)
  SCR, employer id, employer bank routing code, creation date, time HHMM, salary month MMYYYY, EDR count, total, AED,
       reference   (one, last line)
Employee id 14 digits, employer id 13 digits (zero padded), routing code 9 digits, no negative amount, a period inside
one calendar month. File name: employer id + YYMMDD + HHMMSS. Test the first file with the employer's own bank."""
import re

import pytz

from odoo import api, fields, models
from odoo.exceptions import ValidationError

# rule code -> variable component; every other earning is fixed pay
COMPONENTS = ('housing', 'conveyance', 'medical', 'passage', 'overtime', 'other', 'encashment')
COMPONENT_OF = {
    'HOUSING': 'housing', 'TRANSPORT': 'conveyance', 'OVERTIME': 'overtime', 'OVERTIME_NIGHT': 'overtime',
    'OVERTIME_REST': 'overtime', 'OTHER_ALW': 'other', 'BONUS': 'other', 'AE_GRATUITY': 'other',
    'EOS': 'other', 'LEAVE_PAY': 'encashment'}
# what absorbs a deduction the fixed pay cannot cover, first to last
REDUCE = ('other', 'overtime', 'encashment', 'passage', 'medical', 'conveyance', 'housing')


def digits(value, length):
    """The digits of an identifier, zero padded; '' when it is missing, too long, or not a number."""
    text = re.sub(r'[\s-]', '', value or '')
    return text.zfill(length) if text.isdigit() and len(text) <= length else ''


class ResBank(models.Model):
    _inherit = 'res.bank'

    nc_routing_code = fields.Char('UAE routing code', help='The 9 digit code the Central Bank of the UAE gave the '
                                                           'bank or exchange house (WPS files).')

    @api.constrains('nc_routing_code')
    def _check_nc_routing_code(self):
        for bank in self:
            if bank.nc_routing_code and not re.fullmatch(r'\d{9}', bank.nc_routing_code):
                raise ValidationError(self.env._('A UAE routing code has exactly 9 digits.'))


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_wps_employer_id = fields.Char('MOHRE establishment number', help='The Employer Unique ID of the WPS file.')
    nc_wps_bank_id = fields.Many2one('res.partner.bank', 'Salaries bank account',
                                     domain="[('partner_id', '=', partner_id)]",
                                     help="The company account the salaries are paid from; its bank needs a UAE "
                                          "routing code.")

    @api.constrains('nc_wps_employer_id', 'nc_wps_bank_id')
    def _check_nc_wps(self):
        for company in self:
            if company.nc_wps_employer_id and not digits(company.nc_wps_employer_id, 13):
                raise ValidationError(self.env._('The MOHRE establishment number is a number of up to 13 digits.'))
            if company.nc_wps_bank_id and company.nc_wps_bank_id.partner_id != company.partner_id:
                raise ValidationError(self.env._("The salaries bank account must be the company's own account."))


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    nc_mohre_person_id = fields.Char('MOHRE person number', groups='hr.group_hr_user', copy=False,
                                     help='The 14 digit personal number on the labour card (not the Emirates ID).')

    @api.constrains('nc_mohre_person_id')
    def _check_nc_mohre_person_id(self):
        for employee in self:
            if employee.nc_mohre_person_id and not digits(employee.nc_mohre_person_id, 14):
                raise ValidationError(self.env._('The MOHRE person number is a number of up to 14 digits.'))


class PayrollPaymentFile(models.TransientModel):
    _inherit = 'ncollection.payroll.payment.file'

    file_format = fields.Selection(selection_add=[('wps', 'UAE WPS (SIF)')], ondelete={'wps': 'set default'})

    @api.model
    def _nc_default_format(self, company):
        return 'wps' if company.country_id.code == 'AE' else super()._nc_default_format(company)

    def _nc_problems(self, slips):
        problems = super()._nc_problems(slips)
        if self.file_format != 'wps':
            return problems
        company = self.company_id
        if company.currency_id.name != 'AED':
            problems.append(self.env._('WPS pays in AED only; the company currency is %s.', company.currency_id.name))
        if not digits(company.nc_wps_employer_id, 13):
            problems.append(self.env._('The company has no MOHRE establishment number (Payroll Settings).'))
        if not company.nc_wps_bank_id.bank_id.nc_routing_code:
            problems.append(self.env._('The company has no salaries bank account with a UAE routing code '
                                       '(Payroll Settings).'))
        if len({(slip.date_to.year, slip.date_to.month) for slip in slips}) > 1:
            problems.append(self.env._('A WPS file is for one salary month only.'))
        seen = {}
        for slip in slips:
            employee, name = slip.employee_id, slip.employee_id.name
            if (slip.date_from.year, slip.date_from.month) != (slip.date_to.year, slip.date_to.month):
                problems.append(self.env._('%s: the payslip period must stay inside one month.', name))
            if employee in seen.values():
                problems.append(self.env._('%s: two payslips in the same file.', name))
            person = digits(employee.nc_mohre_person_id, 14)
            if not person:
                problems.append(self.env._('%s: no MOHRE person number.', name))
            elif person in seen and seen[person] != employee:
                problems.append(self.env._('%(name)s and %(other)s have the same MOHRE person number.', name=name,
                                           other=seen[person].name))
            seen[person or employee.id] = employee
            split = slip._nc_bank_split() if slip._nc_net() > 0 else []
            if len(split) > 1:
                problems.append(self.env._('%s: WPS pays a salary to one account; the employee splits it.', name))
            for account, _amount in split[:1]:
                if not re.fullmatch(r'AE\d{21}', account.sanitized_acc_number or ''):
                    problems.append(self.env._('%s: the bank account is not a UAE IBAN.', name))
                if not account.bank_id.nc_routing_code:
                    problems.append(self.env._('%s: the bank of the account has no UAE routing code.', name))
        return problems

    @api.model
    def _nc_wps_split(self, slip):
        """(fixed, {component: amount}), all >= 0 and adding up to the net salary: deductions lower the fixed pay
        first, then the variable components."""
        currency = slip.company_id.currency_id
        parts = dict.fromkeys(COMPONENTS, 0.0)
        for line in slip.line_ids:
            component = COMPONENT_OF.get(line.code)
            if component:
                parts[component] += line.total
        parts = {key: currency.round(max(value, 0.0)) for key, value in parts.items()}
        fixed = currency.round(slip._nc_net() - sum(parts.values()))
        for key in REDUCE:
            if fixed >= 0:
                break
            taken = min(parts[key], -fixed)
            parts[key] = currency.round(parts[key] - taken)
            fixed = currency.round(fixed + taken)
        return fixed, parts

    def _nc_build_wps(self, slips):
        company = self.company_id
        now = pytz.UTC.localize(fields.Datetime.now()).astimezone(pytz.timezone('Asia/Dubai'))
        employer = digits(company.nc_wps_employer_id, 13)
        rows, total = [], 0.0
        for slip in slips:
            account = slip._nc_bank_split()[0][0]
            person, routing = digits(slip.employee_id.nc_mohre_person_id, 14), account.bank_id.nc_routing_code
            fixed, parts = self._nc_wps_split(slip)
            variable = sum(parts.values())
            total += fixed + variable
            unpaid = sum(slip.input_line_ids.filtered(lambda i: i.code == 'UNPAID_DAYS').mapped('amount'))
            rows.append(['EDR', person, routing, account.sanitized_acc_number, slip.date_from, slip.date_to,
                         (slip.date_to - slip.date_from).days + 1, '%.2f' % fixed, '%.2f' % variable,
                         int(unpaid + 0.5)])
            if variable:
                rows.append(['EVP', person, routing] + ['%.2f' % parts[key] for key in COMPONENTS])
        reference = re.sub(r'[^A-Za-z0-9 ]', '', slips.payslip_run_id[:1].name or '')[:35].strip()
        rows.append(['SCR', employer, company.nc_wps_bank_id.bank_id.nc_routing_code, now.strftime('%Y-%m-%d'),
                     now.strftime('%H%M'), slips[0].date_to.strftime('%m%Y'), len(slips), '%.2f' % total, 'AED',
                     reference])
        content = ''.join(','.join(str(cell) for cell in row) + '\r\n' for row in rows)
        return employer + now.strftime('%y%m%d%H%M%S') + '.SIF', content.encode('ascii')


class HrPayslip(models.Model):
    _inherit = 'hr.payslip'

    @api.model
    def _nc_employee_warnings(self, employees):
        warnings = super()._nc_employee_warnings(employees)
        if self.env.company.country_id.code == 'AE':
            missing = employees.filtered(lambda e: not digits(e.nc_mohre_person_id, 14))
            warnings.append(self._nc_warning('wps_person', 'warning', self.env._(
                'Employees without a MOHRE person number (WPS)'), missing))
        return warnings

    @api.model
    def _nc_setup_warnings(self):
        warnings = super()._nc_setup_warnings()
        company = self.env.company
        if company.country_id.code == 'AE' and not (
                digits(company.nc_wps_employer_id, 13) and company.nc_wps_bank_id.bank_id.nc_routing_code):
            warnings.append(self._nc_warning('wps_company', 'warning', self.env._(
                'The company data for the WPS file is not complete'), company, action=self._nc_settings_action()))
        return warnings


class PayrollSettings(models.TransientModel):
    _inherit = 'ncollection.payroll.settings'

    company_partner_id = fields.Many2one(related='company_id.partner_id')
    company_country_code = fields.Char(related='company_id.country_id.code')
    nc_wps_employer_id = fields.Char(string='MOHRE establishment number',
                                     help="The Employer Unique ID of the WPS file.")
    nc_wps_bank_id = fields.Many2one(
        'res.partner.bank', string='Salaries bank account', domain="[('partner_id', '=', company_partner_id)]",
        help="The company account the salaries are paid from; its bank needs a UAE routing code.")

    def _nc_setting_fields(self):
        return super()._nc_setting_fields() + ['nc_wps_employer_id', 'nc_wps_bank_id']
