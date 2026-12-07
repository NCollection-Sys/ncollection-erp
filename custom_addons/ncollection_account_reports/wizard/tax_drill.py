# -*- coding: utf-8 -*-
"""R03: a tax report amount opens the journal items that MADE it, and nothing else.

A drillable cell carries ``nc_cell_drill`` (a key the report understands). The report itself answers which journal
items contributed to that cell and by how much (``_nc_cell_contributions``), using its OWN computation - the UAE VAT
201 return re-runs its box computation with a collector, Tax Analysis re-uses its own base / tax rules - never a
search for "invoices with the same rate". The detail is written to a transient list (one row per contribution), so
the user sees, per source: the document, its partner, dates, the tax, rate and group, base / tax / recoverable
amount, the journal entry, its state and currency, and opens the document or the entry. The detail's total is
compared with the figure clicked; any difference is shown as its own row, never hidden.

Security: the run must be one the caller can read, of a company the caller has; the journal items are then read AS
THE USER (record rules apply) in the report's company. A line the user may not read is not listed - and then the
difference row says so, rather than the detail silently not adding up.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

DRILL_COLUMNS = {
    'balance': 'base', 'base': 'base',
    'vat_amount': 'tax', 'tax_amount': 'tax',
    'recoverable_vat': 'recoverable',
}
MAX_DRILL_LINES = 20000


class NcTaxDrillLine(models.TransientModel):
    _name = 'ncollection.tax.drill.line'
    _description = 'Tax Report Source'
    _order = 'is_difference, date, move_name, id'

    run_key = fields.Char(index=True, readonly=True)
    report_label = fields.Char(string='Report Figure', readonly=True)
    box = fields.Char(string='Box', readonly=True)
    move_line_id = fields.Many2one('account.move.line', string='Journal Item', readonly=True, ondelete='cascade')
    move_id = fields.Many2one('account.move', string='Journal Entry', readonly=True, ondelete='cascade')
    move_name = fields.Char(string='Document Number', readonly=True)
    document_type = fields.Char(string='Document Type', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Customer / Supplier', readonly=True)
    invoice_date = fields.Date(string='Invoice / Bill Date', readonly=True)
    date = fields.Date(string='Accounting Date', readonly=True)
    tax_id = fields.Many2one('account.tax', string='Tax', readonly=True)
    tax_rate = fields.Float(string='Tax Rate (%)', readonly=True, digits=(16, 4))
    tax_group_id = fields.Many2one('account.tax.group', string='Tax Group', readonly=True)
    kind = fields.Selection([('base', 'Taxable base'), ('tax', 'Tax amount'), ('recoverable', 'Recoverable tax')],
                            string='Figure', readonly=True)
    amount = fields.Monetary(string='Contribution', readonly=True, currency_field='company_currency_id',
                             help="What this journal item adds to the figure clicked, in the company currency, with "
                                  "the sign it enters with.")
    company_currency_id = fields.Many2one('res.currency', string='Company Currency', readonly=True)
    currency_id = fields.Many2one('res.currency', string='Document Currency', readonly=True)
    amount_currency = fields.Monetary(string='Amount in Currency', readonly=True, currency_field='currency_id')
    state = fields.Selection([('draft', 'Draft'), ('posted', 'Posted'), ('cancel', 'Cancelled')],
                             string='Posting State', readonly=True)
    journal_id = fields.Many2one('account.journal', string='Journal', readonly=True)
    is_difference = fields.Boolean(string='Unreconciled Difference', readonly=True)
    note = fields.Char(readonly=True)

    def action_open_document(self):
        self.ensure_one()
        if not self.move_id:
            return False
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move', 'res_id': self.move_id.id,
                'views': [(False, 'form')], 'target': 'current'}

    def action_open_entry(self):
        self.ensure_one()
        if not self.move_line_id:
            return False
        return {'type': 'ir.actions.act_window', 'res_model': 'account.move.line', 'res_id': self.move_line_id.id,
                'views': [(False, 'form')], 'target': 'current'}


class NcAccountReportCellContributions(models.AbstractModel):
    _inherit = 'ncollection.account.report'

    def _nc_cell_contributions(self, key, column):
        """[(move_line_id, signed amount, tax_id, box)] that make the cell (key, column) of this run."""
        raise UserError(self.env._("This figure has no source detail."))


class NcTaxAnalysisCellContributions(models.TransientModel):
    _inherit = 'ncollection.account.report.tax.analysis'

    def _nc_view_tax(self):
        lines = super()._nc_view_tax()
        side = None
        titles = {v: k for k, v in self._nc_side_titles().items()}
        for row in lines:
            if row.get('tax_id'):
                row['nc_cell_drill'] = 'tax:%s' % row['tax_id']
            elif row.get('label') in titles:
                side = titles[row['label']]
                row['nc_cell_drill'] = 'side:%s' % side
            elif row.get('level') == 0 and row.get('base') is None:
                row['nc_cell_drill'] = 'net'
        return lines

    def _nc_cell_contributions(self, key, column):
        kind = DRILL_COLUMNS.get(column)
        if self.group_by != 'tax' or kind not in ('base', 'tax'):
            raise UserError(self.env._("This figure has no source detail."))
        AML = self.env['account.move.line']
        out = []
        if key.startswith('tax:'):
            taxes = self.env['account.tax'].browse(int(key.split(':')[1]))
        elif key.startswith('side:') and kind == 'tax':
            taxes = None
            sides = [key.split(':')[1]]
        elif key == 'net' and kind == 'tax':
            taxes = None
            sides = ['sale', 'purchase']
        else:
            raise UserError(self.env._("This figure has no source detail."))
        if kind == 'base':
            domain = self._nc_tax_domain() + [('tax_ids', 'in', taxes.ids), ('tax_line_id', '=', False),
                                              ('display_type', '=', 'product')]
            for line in AML.search(domain, limit=MAX_DRILL_LINES + 1):
                for tax in line.tax_ids & taxes:
                    side = tax.type_tax_use
                    if side in ('sale', 'purchase'):
                        out.append((line.id, self._signed(side, line.balance), tax.id, ''))
            return out
        domain = self._nc_tax_domain() + [('tax_line_id', '!=', False)]
        if taxes is not None:
            domain.append(('tax_line_id', 'in', taxes.ids))
        for line in AML.search(domain, limit=MAX_DRILL_LINES + 1):
            side = line.tax_line_id.type_tax_use
            if side not in ('sale', 'purchase') or (taxes is None and side not in sides):
                continue
            amount = self._signed(side, line.balance)
            if key == 'net' and side == 'purchase':
                amount = -amount
            out.append((line.id, amount, line.tax_line_id.id, ''))
        return out


class NcReportServiceCellDrill(models.AbstractModel):
    _inherit = 'ncollection.report.service'

    @api.model
    def nc_report_drill_cell(self, model, wizard_id, key, column, label=''):
        """The sources of ONE figure of a tax report run, as a list action (see the module docstring)."""
        Model = self._nc_engine_model(model)
        wizard = Model.browse(self._nc_int(wizard_id)).exists()
        if not wizard:
            raise UserError(self.env._("The report run expired — apply the filters again."))
        wizard.check_access('read')
        if wizard.company_id not in self.env.user.company_ids:
            raise AccessError(self.env._("You are not allowed to report on this company."))
        if not isinstance(key, str) or not isinstance(column, str) or column not in DRILL_COLUMNS:
            raise UserError(self.env._("This request is not valid."))
        wizard = wizard._nc_in_own_company()
        figure = None
        for row in wizard._nc_compute_lines():
            if row.get('nc_cell_drill') == key:
                figure = row.get(column) or 0.0
                break
        if figure is None:
            raise UserError(self.env._("This figure has no source detail."))
        contributions = wizard._nc_cell_contributions(key, column)
        if len(contributions) > MAX_DRILL_LINES:
            raise UserError(self.env._("This figure has more than %s sources: narrow the period first.",
                                       MAX_DRILL_LINES))
        env = wizard.env
        lines = env['account.move.line'].browse([c[0] for c in contributions])
        readable = lines._filtered_access('read') if hasattr(lines, '_filtered_access') else lines
        readable_ids = set(readable.ids)
        currency = wizard.company_id.currency_id
        kind = DRILL_COLUMNS[column]
        run_key = '%s:%s:%s:%s' % (Model._name, wizard.id, key, column)
        Drill = env['ncollection.tax.drill.line']
        Drill.search([('run_key', '=', run_key), ('create_uid', '=', self.env.uid)]).unlink()
        types = dict(env['account.move']._fields['move_type']._description_selection(env))
        title = '%s — %s' % (str(label or key)[:80], currency.format(figure))
        vals_list = []
        total = 0.0
        for line_id, amount, tax_id, box in contributions:
            if line_id not in readable_ids:
                continue
            line = env['account.move.line'].browse(line_id)
            move = line.move_id
            tax = env['account.tax'].browse(tax_id)
            total += amount
            vals_list.append({
                'run_key': run_key, 'report_label': title, 'box': box, 'move_line_id': line.id, 'move_id': move.id,
                'move_name': move.name, 'document_type': types.get(move.move_type, ''),
                'partner_id': (line.partner_id or move.partner_id).id, 'invoice_date': move.invoice_date,
                'date': line.date, 'tax_id': tax.id, 'tax_rate': tax.amount if tax.amount_type == 'percent' else 0.0,
                'tax_group_id': tax.tax_group_id.id, 'kind': kind, 'amount': currency.round(amount),
                'company_currency_id': currency.id, 'currency_id': line.currency_id.id,
                'amount_currency': line.amount_currency, 'state': move.state, 'journal_id': move.journal_id.id,
            })
        difference = currency.round(figure - total)
        if not currency.is_zero(difference):
            hidden = len(contributions) - len(vals_list)
            vals_list.append({
                'run_key': run_key, 'report_label': title, 'is_difference': True, 'kind': kind,
                'amount': difference, 'company_currency_id': currency.id,
                'note': (self.env._("%s source(s) you are not allowed to read", hidden) if hidden else
                         self.env._("Rounding between the figure shown and the sum of its sources")),
            })
        Drill.create(vals_list)
        action = {
            'type': 'ir.actions.act_window', 'name': title, 'res_model': 'ncollection.tax.drill.line',
            'view_mode': 'list', 'views': [(env.ref('ncollection_account_reports.view_nc_tax_drill_line_list').id,
                                            'list')],
            'domain': [('run_key', '=', run_key), ('create_uid', '=', self.env.uid)],
            'context': {'create': False, 'edit': False, 'delete': False},
            'target': 'current',
        }
        return self._nc_in_report_company(wizard, action)
