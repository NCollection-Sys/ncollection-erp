# -*- coding: utf-8 -*-
"""Payment reminders: which customers are late, how late, and the e-mail that is due to each.

Levels are data (days late, subject, text). A customer moves up one level at a time, never twice within the same step.
Nothing is sent by itself unless the company switches automatic sending on; the e-mail lists the overdue invoices from
the same residuals the customer's statement shows."""
from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import email_normalize, format_date, formatLang

_BATCH = 50


class NcFollowupLevel(models.Model):
    _name = 'ncollection.followup.level'
    _description = 'Payment Reminder Level'
    _order = 'delay, id'
    _check_company_auto = True

    name = fields.Char(required=True, translate=True)
    delay = fields.Integer(string='Days Late', required=True, default=15,
                           help="Sent when the oldest unpaid invoice is at least this many days past its due date.")
    subject = fields.Char(required=True, translate=True)
    body = fields.Html(string='Message', required=True, translate=True, sanitize=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)

    _delay_unique = models.Constraint('UNIQUE(company_id, delay)',
                                      "Two reminder levels of a company cannot have the same number of days.")
    _delay_positive = models.Constraint('CHECK(delay >= 0)', "The number of days cannot be negative.")


class ResPartner(models.Model):
    _inherit = 'res.partner'

    nc_followup_excluded = fields.Boolean(string='No Payment Reminders', company_dependent=True)
    nc_followup_level_id = fields.Many2one('ncollection.followup.level', string='Last Reminder', copy=False,
                                           company_dependent=True)
    nc_followup_date = fields.Date(string='Reminded On', company_dependent=True, copy=False)
    nc_overdue = fields.Monetary(string='Overdue', compute='_compute_nc_overdue', search='_search_nc_overdue',
                                 currency_field='currency_id', groups='account.group_account_readonly,'
                                                                      'account.group_account_invoice')
    nc_overdue_days = fields.Integer(string='Days Late', compute='_compute_nc_overdue',
                                     groups='account.group_account_readonly,account.group_account_invoice')
    nc_followup_next_id = fields.Many2one(
        'ncollection.followup.level', string='Next Reminder', compute='_compute_nc_overdue',
        groups='account.group_account_readonly,account.group_account_invoice')

    @api.model
    def _nc_overdue_domain(self):
        return [('company_id', '=', self.env.company.id), ('parent_state', '=', 'posted'), ('amount_residual', '>', 0),
                ('account_id.account_type', '=', 'asset_receivable'), ('reconciled', '=', False),
                ('move_id.move_type', 'in', ('out_invoice', 'out_receipt')),
                ('date_maturity', '<', fields.Date.context_today(self))]

    def _nc_overdue_lines(self):
        return self.env['account.move.line'].search(
            self._nc_overdue_domain() + [('partner_id', 'child_of', self.commercial_partner_id.ids)],
            order='date_maturity, id')

    @api.depends_context('company', 'uid')
    def _compute_nc_overdue(self):
        today = fields.Date.context_today(self)
        levels = self.env['ncollection.followup.level'].search([('company_id', '=', self.env.company.id)])
        sums = {}
        for partner, amount, oldest in self.env['account.move.line']._read_group(
                self._nc_overdue_domain() + [('partner_id', 'child_of', self.commercial_partner_id.ids)],
                ['partner_id'], ['amount_residual:sum', 'date_maturity:min']):
            old = sums.get(partner.commercial_partner_id, (0.0, today))
            sums[partner.commercial_partner_id] = (old[0] + amount, min(old[1], oldest))
        for partner in self:
            amount, oldest = sums.get(partner.commercial_partner_id, (0.0, today))
            partner.nc_overdue, partner.nc_overdue_days = amount, (today - oldest).days
            partner.nc_followup_next_id = partner._nc_next_level(levels) if amount else False

    def _nc_next_level(self, levels):
        """The next level not sent yet, once the customer is late enough and the days between levels have passed."""
        self.ensure_one()
        sent = self.nc_followup_level_id
        later = levels.filtered(lambda le: not sent or le.delay > sent.delay)
        level = later[:1]
        if not level or self.nc_overdue_days < level.delay:
            return False
        if sent and self.nc_followup_date and (
                fields.Date.context_today(self) - self.nc_followup_date).days < level.delay - sent.delay:
            return False
        return level

    @api.model
    def _search_nc_overdue(self, operator, value):
        values = set(value) if operator in ('in', 'not in') else {value}
        if operator not in ('>', '=', '!=', 'in', 'not in') or values != {0}:
            return NotImplemented
        late = [p.commercial_partner_id.id for p, in self.env['account.move.line']._read_group(
            self._nc_overdue_domain(), ['partner_id'])]
        return [('id', 'not in' if operator in ('=', 'in') else 'in', late)]

    # ------------------------------------------------------------ sending
    def action_nc_send_reminder(self):
        """Send each selected customer the reminder that is due (or, when none is, the last one again)."""
        if not self.env.user.has_group('account.group_account_invoice'):
            raise AccessError(self.env._("Payment reminders are sent by the accounting team."))
        sent, skipped = self._nc_send_reminders(force=True)
        message = self.env._("%s reminders sent.", sent)
        if skipped:
            message += ' ' + self.env._("Not sent: %s.", ', '.join(skipped[:10]))
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': 'success' if sent else 'warning', 'message': message, 'sticky': bool(skipped),
                           'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def _nc_send_reminders(self, force=False):
        sent, skipped = 0, []
        levels = self.env['ncollection.followup.level'].search([('company_id', '=', self.env.company.id)])
        if not levels:
            raise UserError(self.env._(
                "There is no reminder level yet. Create one in Configuration > Payment Reminders."))
        for partner in self.commercial_partner_id:
            level = partner.nc_followup_next_id or (force and (partner.nc_followup_level_id or levels[:1]))
            reason = None
            if partner.nc_followup_excluded:
                reason = self.env._("%s (no reminders)", partner.name)
            elif not partner.nc_overdue:
                reason = self.env._("%s (nothing overdue)", partner.name)
            elif not partner._nc_can_be_reminded(level):
                reason = self.env._("%s (no e-mail address)", partner.name)
            elif partner.nc_followup_date == fields.Date.context_today(self):
                reason = self.env._("%s (already reminded today)", partner.name)
            if reason or not level:
                skipped += [reason] if reason else []
                continue
            partner._nc_send_reminder(level)
            sent += 1
        return sent, skipped

    def _nc_can_be_reminded(self, level):
        """Whether that level reaches this customer; a companion module adds other ways than e-mail."""
        self.ensure_one()
        return bool(email_normalize(self.email or ''))

    def _nc_send_reminder(self, level):
        self.ensure_one()
        self.check_access('read')
        level = level.with_context(lang=self.lang or self.env.lang)
        lines = self._nc_overdue_lines()
        # Sent for the company by whoever does its invoicing, who need not be allowed to edit customers.
        # A customer is shared by the companies and open to sales people, so the invoices and amounts go to the
        # customer alone; the history says only that a reminder went out.
        sender = {'author_id': self.env.user.partner_id.id, 'email_from': self.env.company.email_formatted or None}
        partner = self.sudo().with_context(lang=self.lang or self.env.lang)
        if email_normalize(self.email or ''):
            partner.message_notify(
                body=level.body + self._nc_overdue_table(lines), subject=level.subject, partner_ids=self.ids,
                email_layout_xmlid='mail.mail_notification_light', **sender)
        partner.message_post(body=self.env._("Payment reminder sent: %s", level.subject), subtype_xmlid='mail.mt_note',
                             **sender)
        self.sudo().write({'nc_followup_level_id': level.id, 'nc_followup_date': fields.Date.context_today(self)})

    def _nc_overdue_table(self, lines):
        env = self.with_context(lang=self.lang or self.env.lang).env
        cell = Markup('<td style="padding:6px 10px;border-bottom:1px solid #dbe6ec;">%s</td>')
        head = Markup('').join(cell % text for text in (
            env._("Invoice"), env._("Due Date"), env._("Days Late"), env._("Amount Due")))
        today = fields.Date.context_today(self)
        rows = Markup('').join(
            Markup('<tr>%s</tr>') % Markup('').join(cell % text for text in (
                line.move_id.name, format_date(env, line.date_maturity), (today - line.date_maturity).days,
                formatLang(env, line.amount_residual_currency, currency_obj=line.currency_id))) for line in lines)
        total = formatLang(env, sum(lines.mapped('amount_residual')), currency_obj=self.env.company.currency_id)
        return Markup(
            '<table style="border-collapse:collapse;margin:12px 0;">'
            '<thead><tr style="font-weight:bold;">%s</tr></thead>'
            '<tbody>%s</tbody></table><p><strong>%s: %s</strong></p>') % (head, rows, env._("Total due"), total)

    @api.model
    def _cron_nc_payment_reminders(self):
        for company in self.env['res.company'].search([('nc_followup_auto', '=', True)]):
            Partner = self.with_company(company)
            late = Partner.search([('nc_overdue', '>', 0)])
            due = late.filtered(lambda p: p.nc_followup_next_id and not p.nc_followup_excluded
                                and p._nc_can_be_reminded(p.nc_followup_next_id))
            self.env['ir.cron']._commit_progress(remaining=len(due))
            for start in range(0, len(due), _BATCH):
                batch = due[start:start + _BATCH]
                batch._nc_send_reminders()
                self.env['ir.cron']._commit_progress(len(batch))
        self._nc_forget_settled()

    @api.model
    def _nc_forget_settled(self):
        """A customer who owes nothing overdue starts again at the first level next time."""
        for company in self.env['res.company'].search([]):
            partners = self.with_company(company).search(
                [('nc_followup_level_id', '!=', False), ('nc_overdue', '=', 0)])
            partners.write({'nc_followup_level_id': False, 'nc_followup_date': False})

    def action_nc_open_overdue(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Overdue Invoices"), 'res_model': 'account.move',
                'view_mode': 'list,form', 'context': {'create': False},
                'domain': [('id', 'in', self._nc_overdue_lines().move_id.ids)]}


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model_create_multi
    def create(self, vals_list):
        companies = super().create(vals_list)
        companies._nc_default_followup_levels()
        return companies

    def _nc_default_followup_levels(self):
        """Every company starts with the levels of the first one, texts and translations included."""
        Level = self.env['ncollection.followup.level'].sudo()
        source = Level.search([], order='company_id, delay')
        source = source.filtered(lambda le: le.company_id == source[:1].company_id)
        for company in self.filtered(lambda c: not c.parent_id):
            if source and not Level.search_count([('company_id', '=', company.id)], limit=1):
                for level in source:
                    level.copy({'company_id': company.id})
