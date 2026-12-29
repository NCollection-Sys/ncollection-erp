# -*- coding: utf-8 -*-
"""Lock dates: Odoo's own five, on one screen, with Odoo's own exceptions. Nothing is stored here."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

_SOFT = ('fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date')
_LOCKS = _SOFT + ('hard_lock_date',)
_MANAGER = 'account.group_account_manager'


class NcLockDates(models.TransientModel):
    _name = 'ncollection.lock.dates'
    _description = 'Lock Dates'

    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    fiscalyear_lock_date = fields.Date(string='Lock Everything', help="No entry dated on or before this day.")
    tax_lock_date = fields.Date(string='Lock Tax Returns', help="No entry with taxes dated on or before this day.")
    sale_lock_date = fields.Date(string='Lock Sales', help="No customer invoice dated on or before this day.")
    purchase_lock_date = fields.Date(string='Lock Purchases', help="No bill dated on or before this day.")
    hard_lock_date = fields.Date(
        string='Lock for Good', help="Like Lock Everything, but it can never be removed or moved back, by anybody.")
    hard_changed = fields.Boolean(compute='_compute_hard_changed')
    hard_confirm = fields.Boolean(string='I understand that this can never be undone')
    exception_ids = fields.Many2many('account.lock_exception', compute='_compute_exceptions', string='Exceptions')
    exception_field = fields.Selection([
        ('fiscalyear_lock_date', 'Everything'), ('tax_lock_date', 'Tax returns'), ('sale_lock_date', 'Sales'),
        ('purchase_lock_date', 'Purchases')], string='Open Again')
    exception_date = fields.Date(string='Lock Date for the Exception',
                                 help="Empty: no lock at all while the exception lasts.")
    exception_user_id = fields.Many2one('res.users', string='For', help="Empty: for everybody.",
                                        default=lambda self: self.env.user)
    exception_hours = fields.Selection([('1', '1 hour'), ('8', '8 hours'), ('24', '1 day'), ('168', '1 week')],
                                       string='During', default='8')
    exception_reason = fields.Char(string='Reason')

    @api.model
    def default_get(self, fields_list):
        vals = super().default_get(fields_list)
        company = self.env.company
        vals.update({name: company[name] for name in _LOCKS if name in fields_list})
        return vals

    @api.depends('hard_lock_date')
    def _compute_hard_changed(self):
        for wizard in self:
            now = wizard.company_id.hard_lock_date
            wizard.hard_changed = bool(wizard.hard_lock_date) and wizard.hard_lock_date != now

    @api.depends('company_id')
    def _compute_exceptions(self):
        for wizard in self:
            wizard.exception_ids = self.env['account.lock_exception'].search(
                [('company_id', '=', wizard.company_id.id), ('state', '=', 'active')])

    def _nc_check(self):
        self.ensure_one()
        if not self.env.user.has_group(_MANAGER):
            raise AccessError(self.env._("Only an Accounting Administrator changes the lock dates."))
        if self.company_id not in self.env.companies:
            raise AccessError(self.env._("This company is not one of yours."))

    def action_save(self):
        self._nc_check()
        if self.hard_changed and not self.hard_confirm:
            raise UserError(self.env._("“Lock for Good” can never be undone. Tick the box to confirm it."))
        company = self.company_id.sudo()
        changed = {name: self[name] for name in _LOCKS if self[name] != company[name]}
        if changed:
            company.write(changed)      # Odoo's own checks: drafts, unmatched bank lines, hard lock never moved back
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success', 'message': self.env._("Lock dates saved."),
                           'next': {'type': 'ir.actions.act_window_close'}}}

    def action_add_exception(self):
        self._nc_check()
        if not self.exception_field or not self.exception_reason:
            raise UserError(self.env._("Choose what to open again and write the reason."))
        self.env['account.lock_exception'].create({
            'company_id': self.company_id.id, 'user_id': self.exception_user_id.id, 'reason': self.exception_reason,
            'end_datetime': fields.Datetime.add(fields.Datetime.now(), hours=int(self.exception_hours or 8)),
            self.exception_field: self.exception_date})
        return self._nc_reopen()

    def action_revoke_exceptions(self):
        self._nc_check()
        self.exception_ids.sudo().action_revoke()
        return self._nc_reopen()

    def _nc_reopen(self):
        return self.env['ir.actions.act_window']._for_xml_id('ncollection_account_closing.action_lock_dates')
