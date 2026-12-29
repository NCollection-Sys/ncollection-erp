# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = 'res.company'

    nc_deferred_expense_account_id = fields.Many2one(
        'account.account', string='Deferred Expense Account', check_company=True,
        domain="[('account_type', 'in', ('asset_current', 'asset_prepayments', 'asset_non_current'))]",
        help="Where a bill that covers several months waits until each month takes its share.")
    nc_deferred_revenue_account_id = fields.Many2one(
        'account.account', string='Deferred Revenue Account', check_company=True,
        domain="[('account_type', 'in', ('liability_current', 'liability_non_current'))]",
        help="Where an invoice that covers several months waits until each month takes its share.")
    nc_deferred_journal_id = fields.Many2one(
        'account.journal', string='Deferral Journal', check_company=True, domain="[('type', '=', 'general')]")
    nc_deferred_method = fields.Selection(
        [('day', 'Days'), ('month', 'Months'), ('full_months', 'Full Months')],
        string='Deferral Based On', default='month', required=True,
        help="Days: every day has the same value.\nMonths: every month has the same value, a part of a month counts "
             "by its days.\nFull Months: every month touched counts as a whole month.")
    nc_followup_auto = fields.Boolean(
        string='Send Payment Reminders Automatically',
        help="Off: reminders are sent only when somebody presses Send. On: once a day, each customer whose next "
             "reminder is due receives it.")
