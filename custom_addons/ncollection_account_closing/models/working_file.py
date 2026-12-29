# -*- coding: utf-8 -*-
"""Working files: the review of a year, account by account. Balances are read from posted journal items, this year and
the one before; the reviewer marks each account and writes what was checked. When everything is reviewed the file is
closed, and a balance that changes afterwards is shown, never hidden."""
from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError


class NcWorkingFile(models.Model):
    _name = 'ncollection.working.file'
    _description = 'Working File'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_to desc, id desc'

    name = fields.Char(required=True, default=lambda self: self.env._("Year-end review"))
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date_from = fields.Date(string='From', required=True, default=lambda self: self._default_year()['date_from'])
    date_to = fields.Date(string='To', required=True, default=lambda self: self._default_year()['date_to'])
    user_id = fields.Many2one('res.users', string='Reviewer', default=lambda self: self.env.user, tracking=True)
    state = fields.Selection([('open', 'In Review'), ('done', 'Closed')], default='open', required=True, readonly=True,
                             tracking=True, copy=False)
    line_ids = fields.One2many('ncollection.working.file.line', 'file_id', copy=False)
    progress = fields.Float(compute='_compute_progress')
    changed_count = fields.Integer(compute='_compute_progress', string='Changed Since Review')

    @api.model
    def _default_year(self):
        return self.env.company.compute_fiscalyear_dates(fields.Date.context_today(self))

    @api.depends('line_ids.status', 'line_ids.changed')
    def _compute_progress(self):
        for file in self:
            done = file.line_ids.filtered(lambda li: li.status == 'reviewed')
            file.progress = len(done) / len(file.line_ids) * 100 if file.line_ids else 0.0
            file.changed_count = len(file.line_ids.filtered('changed'))

    @api.model_create_multi
    def create(self, vals_list):
        files = super().create([dict(vals, state='open') for vals in vals_list])
        files.action_refresh()
        return files

    def write(self, vals):
        if 'state' in vals and not self.env.su:
            raise AccessError(self.env._("Use the buttons of the working file."))
        return super().write(vals)

    def _nc_set_state(self, state):
        self.check_access('write')
        self.sudo().state = state

    def _nc_balances(self, year_back=False):
        """{account: balance at the end}: carried forward for balance sheet accounts, of the period for the others."""
        self.ensure_one()
        company = self.company_id
        start, end = self.date_from, self.date_to
        if year_back:
            previous = company.compute_fiscalyear_dates(fields.Date.subtract(start, days=1))
            start, end = previous['date_from'], previous['date_to']
        base = [('company_id', '=', company.id), ('parent_state', '=', 'posted'), ('date', '<=', end)]
        read = self.env['account.move.line']._read_group
        out = dict(read(base + [('account_id.include_initial_balance', '=', True)], ['account_id'], ['balance:sum']))
        out.update(read(base + [('account_id.include_initial_balance', '=', False), ('date', '>=', start)],
                        ['account_id'], ['balance:sum']))
        return out

    def action_refresh(self):
        for file in self:
            if file.state == 'done':
                raise UserError(self.env._("This file is closed. Reopen it to refresh the balances."))
            now, before = file._nc_balances(), file._nc_balances(year_back=True)
            known = {line.account_id: line for line in file.line_ids}
            commands = []
            accounts = self.env['account.account'].union(*now, *before).with_company(file.company_id)
            for account in accounts.sorted(lambda a: a.code or ''):
                vals = {'balance': now.get(account, 0.0), 'balance_previous': before.get(account, 0.0)}
                line = known.get(account)
                commands.append(Command.update(line.id, vals) if line else Command.create(
                    dict(vals, account_id=account.id)))
            file.line_ids = commands

    def action_close(self):
        for file in self:
            left = file.line_ids.filtered(lambda li: li.status != 'reviewed' or li.changed)
            if left:
                raise UserError(self.env._("%s accounts are still to review.", len(left)))
            file._nc_set_state('done')

    def action_reopen(self):
        self._nc_set_state('open')

    def action_open_lines(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.name, 'res_model': 'ncollection.working.file.line',
                'view_mode': 'list', 'domain': [('file_id', '=', self.id)],
                'context': {'create': False, 'search_default_todo': 1}}


class NcWorkingFileLine(models.Model):
    _name = 'ncollection.working.file.line'
    _description = 'Working File Account'
    _order = 'account_type, id'

    file_id = fields.Many2one('ncollection.working.file', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='file_id.company_id', store=True)
    currency_id = fields.Many2one(related='file_id.currency_id')
    account_id = fields.Many2one('account.account', required=True, readonly=True)
    account_type = fields.Selection(related='account_id.account_type', store=True)
    balance = fields.Monetary(readonly=True)
    balance_previous = fields.Monetary(string='Previous Year', readonly=True)
    variation = fields.Monetary(compute='_compute_variation')
    status = fields.Selection([('todo', 'To Review'), ('question', 'Question'), ('reviewed', 'Reviewed')],
                              default='todo', required=True)
    note = fields.Text(string='What was checked')
    reviewed_balance = fields.Monetary(readonly=True)
    reviewed_by = fields.Many2one('res.users', readonly=True)
    changed = fields.Boolean(compute='_compute_variation', help="The balance changed after it was reviewed.")

    @api.depends('balance', 'balance_previous', 'status', 'reviewed_balance')
    def _compute_variation(self):
        for line in self:
            line.variation = line.balance - line.balance_previous
            line.changed = line.status == 'reviewed' and bool(
                line.currency_id.compare_amounts(line.balance, line.reviewed_balance))

    def write(self, vals):
        if {'status', 'note'} & vals.keys() and any(line.file_id.state == 'done' for line in self):
            raise UserError(self.env._("This file is closed. Reopen it to change the review."))
        res = super().write(vals)
        if vals.get('status') == 'reviewed':
            for line in self:
                super(NcWorkingFileLine, line).write({'reviewed_balance': line.balance, 'reviewed_by': self.env.uid})
        return res

    def action_review(self):
        self.write({'status': 'reviewed'})

    def action_open_items(self):
        self.ensure_one()
        file = self.file_id
        return {'type': 'ir.actions.act_window', 'name': self.account_id.display_name,
                'res_model': 'account.move.line',
                'view_mode': 'list', 'context': {'create': False},
                'domain': [('account_id', '=', self.account_id.id), ('company_id', '=', self.company_id.id),
                           ('parent_state', '=', 'posted'),
                           ('date', '>=', file.date_from), ('date', '<=', file.date_to)]}
