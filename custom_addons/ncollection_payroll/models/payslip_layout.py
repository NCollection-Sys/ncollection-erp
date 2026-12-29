# -*- coding: utf-8 -*-
"""The printed payslip: what it shows and how its tables look (Payroll > Configuration > Payslip Layout).

The letterhead, colours, tables and font are the company's own document layout, the same as on its invoices, and the
payslip has its row in Print Settings like them; this screen decides the payslip's sections. The preview is the real
report on the last payslip."""
import re

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

STYLES = [('document', 'Company design'), ('boxed', 'Boxed'), ('striped', 'Striped rows'),
          ('bold', 'Bold headings'), ('compact', 'Compact')]
MONTHS = [('1', 'January'), ('2', 'February'), ('3', 'March'), ('4', 'April'), ('5', 'May'), ('6', 'June'),
          ('7', 'July'), ('8', 'August'), ('9', 'September'), ('10', 'October'), ('11', 'November'),
          ('12', 'December')]
_FILENAME_UNSAFE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
LAYOUT_FIELDS = ('nc_slip_style', 'nc_slip_days', 'nc_slip_company_cost', 'nc_slip_ytd', 'nc_ytd_month',
                 'nc_payslip_leave_balance', 'nc_slip_bank', 'nc_slip_signature', 'nc_slip_note')


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_slip_style = fields.Selection(STYLES, string='Tables', default='document', required=True)
    nc_slip_days = fields.Boolean('Days and hours', default=True)
    nc_slip_company_cost = fields.Boolean("Employer's contributions")
    nc_slip_ytd = fields.Boolean('Total since the start of the year')
    nc_ytd_month = fields.Selection(MONTHS, string='The year starts in', default='1', required=True)
    nc_slip_bank = fields.Boolean('Bank account (last digits)', default=True)
    nc_slip_signature = fields.Boolean('Signature lines', default=True)
    nc_slip_note = fields.Text('Text at the end')


class PayrollDocument(models.AbstractModel):
    """What the two printed documents ask about the design they print in."""
    _name = 'ncollection.payroll.document'
    _description = 'Printed payroll document'

    def _nc_professional_layout(self):
        # the layout is a view, which only administrators read: one technical key, nothing else
        return self.company_id.sudo().external_report_layout_id.key == 'ncollection_branding.external_layout_nc'

    def _nc_print_rtl(self):
        """The same answer the letterhead gives: Print Settings first, then the language of the document."""
        choice = self.env['ncollection.document.type']._nc_print_options(self, self.company_id)['direction']
        if choice in ('ltr', 'rtl'):
            return choice == 'rtl'
        return self.env['res.lang']._get_data(code=self.env.lang or 'en_US').direction == 'rtl'


class HrPayslip(models.Model):
    _name = 'hr.payslip'
    _inherit = ['hr.payslip', 'nc.document.print.mixin', 'ncollection.payroll.document']

    def _nc_print_report(self):
        return self.env.ref('payroll.action_report_payslip')

    def _nc_print_kind_label(self):
        return self.env._('Payslip')

    def _nc_print_filename(self):
        self.ensure_one()
        name = '%s - %s - %s' % (self._nc_print_kind_label(), self.employee_id.name, self.date_to.strftime('%m-%Y'))
        return _FILENAME_UNSAFE.sub('-', name).strip(' .-')[:120]

    def _nc_layout(self):
        """The company's choices; the layout screen previews its own, not saved yet."""
        company = self.company_id.sudo()
        values = {name: company[name] for name in LAYOUT_FIELDS}
        preview = self.env.context.get('nc_payslip_layout')
        if isinstance(preview, dict):                   # what is shown only, never a figure
            values.update({name: preview[name] for name in LAYOUT_FIELDS if name in preview})
        return values

    def _nc_print_lang(self):
        """The language fixed in Print Settings, else that of the employee, else that of who prints."""
        codes = [code for code, _name in self.env['res.lang'].get_installed()]
        choice = self.env['ncollection.document.type']._nc_print_options(self, self.company_id)['print_lang']
        wanted = (self.company_id.partner_id.lang if choice == 'company' else choice, self.employee_id.sudo().lang,
                  self.env.context.get('lang'), self.env.user.lang)
        return next((code for code in wanted if code in codes), 'en_US')

    def _nc_print_details(self):
        """[(label, value, direction)] of who and when; what is not known is left out rather than printed as a dash."""
        self.ensure_one()
        employee, env = self.employee_id.sudo(), self.env
        day = env['ir.qweb.field.date'].value_to_html
        rows = [
            (env._('Employee'), employee.name, 'auto'),
            (env._('Job position'), self.nc_job_id.sudo().name, 'auto'),
            (env._('Department'), self.nc_department_id.sudo().name, 'auto'),
            (env._('Employee ID'), employee.barcode or employee.identification_id, 'ltr'),
            (env._('Period'), '%s - %s' % (day(self.date_from, {}), day(self.date_to, {})), 'auto'),
            (env._('Paid days'), '%g' % round(self.nc_worked_days, 2), 'ltr'),
            (env._('Payslip number'), self.number, 'ltr'),
            (env._('Bank account'), self._nc_layout()['nc_slip_bank'] and self._nc_bank_to_print(), 'ltr'),
        ]
        return [row for row in rows if row[1]]

    def _nc_net_in_words(self):
        """The net salary in words, from the service of the receipts and cheques when the system has it."""
        if 'ncollection.amount.words' not in self.env or self.nc_net_amount <= 0:
            return ''
        try:
            return self.env['ncollection.amount.words'].convert(
                self.nc_net_amount, self.company_id.currency_id,
                lang='ar' if (self.env.lang or '').startswith('ar') else 'en')
        except UserError:                               # a currency without a wording: the figure is enough
            return ''

    def _nc_print_sections(self):
        """[(title, lines, total)]: pay, deductions, and the employer's contributions when the company shows them."""
        self.ensure_one()
        layout, totals = self._nc_layout(), {}
        if layout['nc_slip_ytd']:
            totals = self._nc_year_totals(int(layout['nc_ytd_month'] or 1))
        kinds = {'earnings': [], 'deductions': [], 'company': []}
        for line in self.line_ids.sorted(lambda ln: (ln.sequence, ln.id)):
            category = line.category_id
            while category.parent_id:
                category = category.parent_id
            if line.code in ('GROSS', 'NET') or not line.total or category.code in ('GROSS', 'NET'):
                continue
            kind = {'DED': 'deductions', 'COMP': 'company'}.get(category.code, 'earnings')
            if not line.appears_on_payslip and kind != 'company':
                continue
            kinds[kind].append({'name': line.salary_rule_id.name or line.name, 'quantity': line.quantity,
                                'total': line.total, 'year': totals.get(line.code, 0.0)})
        titles = {'earnings': self.env._('Earnings'), 'deductions': self.env._('Deductions'),
                  'company': self.env._("Employer's contributions")}
        return [{'kind': kind, 'title': titles[kind], 'lines': lines, 'total': sum(row['total'] for row in lines),
                 'year': sum(row['year'] for row in lines)}
                for kind, lines in kinds.items() if lines and (kind != 'company' or layout['nc_slip_company_cost'])]

    def _nc_year_totals(self, first_month):
        """{rule code: total} of the confirmed payslips since the start of the payroll year, this one included."""
        start = self.date_to.replace(day=1, month=first_month)
        if start > self.date_to:
            start -= relativedelta(years=1)
        slips = self.sudo().search([
            ('employee_id', '=', self.employee_id.id), ('company_id', '=', self.company_id.id),
            ('state', '=', 'done'), ('date_to', '>=', start), ('date_to', '<=', self.date_to)]) | self.sudo()
        totals = {}
        for line in slips.line_ids:
            totals[line.code] = totals.get(line.code, 0.0) + line.total
        return totals

    def _nc_bank_to_print(self):
        account = self.employee_id.sudo().primary_bank_account_id
        number = account.sanitized_acc_number or ''
        return '%s •••• %s' % (account.bank_id.name or '', number[-4:]) if number else ''


class PayslipLayout(models.TransientModel):
    _name = 'ncollection.payroll.payslip.layout'
    _description = 'Payslip Layout'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    nc_slip_style = fields.Selection(STYLES, string='Tables', required=True, default='document')
    nc_slip_days = fields.Boolean('Days and hours')
    nc_slip_company_cost = fields.Boolean("Employer's contributions")
    nc_slip_ytd = fields.Boolean('Total since the start of the year')
    nc_ytd_month = fields.Selection(MONTHS, string='The year starts in', required=True, default='1')
    nc_payslip_leave_balance = fields.Boolean('Leave balance')
    nc_slip_bank = fields.Boolean('Bank account (last digits)')
    nc_slip_signature = fields.Boolean('Signature lines')
    nc_slip_note = fields.Text('Text at the end')
    preview = fields.Html(compute='_compute_preview', sanitize=False)
    has_payslip = fields.Boolean(compute='_compute_preview')

    @api.model
    def default_get(self, fields_list):
        values, company = super().default_get(fields_list), self.env.company.sudo()
        values.update({name: company[name] for name in LAYOUT_FIELDS if name in fields_list})
        return values

    @api.depends(*LAYOUT_FIELDS)
    def _compute_preview(self):
        for wizard in self:
            slip = self.env['hr.payslip'].search(
                [('company_id', '=', wizard.company_id.id), ('line_ids', '!=', False)],
                order='date_to desc, id desc', limit=1)
            wizard.has_payslip = bool(slip)
            layout = {name: wizard[name] for name in LAYOUT_FIELDS}
            wizard.preview = self.env['ir.actions.report'].with_context(nc_payslip_layout=layout)._render_qweb_html(
                'payroll.action_report_payslip', slip.ids)[0].decode() if slip else False

    def action_save(self):
        self.ensure_one()
        if not self.env.user.has_group('payroll.group_payroll_manager'):
            raise AccessError(self.env._("Only a payroll manager changes the payroll settings."))
        if self.company_id not in self.env.companies:
            raise AccessError(self.env._("These settings belong to another company."))
        self.company_id.sudo().write({name: self[name] for name in LAYOUT_FIELDS})
        return {'type': 'ir.actions.act_window_close'}


class HrPayslipRun(models.Model):
    _name = 'hr.payslip.run'
    _inherit = ['hr.payslip.run', 'ncollection.payroll.document']

    def action_nc_print_payslips(self):
        """One PDF with the payslips of the batch."""
        slips = self.slip_ids.filtered(lambda s: s.state != 'cancel' and s.line_ids)
        return self.env.ref('payroll.action_report_payslip').report_action(slips)

    def action_nc_print_journal(self):
        return self.env.ref('ncollection_payroll.action_report_payroll_journal').report_action(self)

    def _nc_journal_table(self):
        """The payroll journal: one row per employee, one column per salary rule that gave a figure."""
        self.ensure_one()
        slips = self.slip_ids.filtered(lambda s: s.state != 'cancel').sorted(lambda s: s.employee_id.name or '')
        lines = slips.line_ids.filtered('total')
        rules = lines.salary_rule_id.sorted(lambda r: (r.sequence, r.id))
        # OCA keeps one line per rule and payslip; the same code of two structures is one column
        columns = []
        for rule in rules:
            if rule.code not in [code for code, _name in columns]:
                columns.append((rule.code, rule.name))
        rows = []
        for slip in slips:
            by_code = {}
            for line in slip.line_ids:
                by_code[line.code] = by_code.get(line.code, 0.0) + line.total
            rows.append({'slip': slip, 'figures': [by_code.get(code, 0.0) for code, _name in columns]})
        totals = [sum(row['figures'][index] for row in rows) for index in range(len(columns))]
        return {'columns': columns, 'rows': rows, 'totals': totals, 'departments': bool(slips.nc_department_id)}
