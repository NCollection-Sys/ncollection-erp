# -*- coding: utf-8 -*-
"""Settings > E-Invoicing: the one page of everything a company decides about UAE e-invoicing.

The page (static/src/settings) shows and changes the records that always held these settings: the company's
``ncollection.einvoice.config``, its connections, and the identifiers on its own contact. Nothing is stored twice.
Every call passes two checks, whatever the browser shows: the workspace's level on the ``einvoicing`` section
(ncollection_core settings policy) and the e-invoicing manager group.

What the page does NOT do: put a provider to use, confirm production or change a credential. Those stay with the
activation steps on the connection itself; the page opens it."""

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..lib import codelists

SECTION = 'einvoicing'
MANAGER = 'ncollection_uae_einvoicing.group_einvoice_manager'
CONFIG_FIELDS = ('enabled', 'auto_send', 'email_pdf_copy', 'print_template', 'print_check_code',
                 'default_payment_means_code', 'alert_user_id')
COMPANY_FIELDS = ('nc_trn', 'nc_tin', 'company_registry', 'nc_legal_reg_type', 'nc_legal_reg_authority')
LINKS = {
    'tax_map': 'action_einvoice_tax_map', 'payment_map': 'action_einvoice_payment_map',
    'holidays': 'action_einvoice_holiday', 'webhooks': 'action_einvoice_webhook',
    'monitoring': 'action_einvoice_monitor', 'documents': 'action_einvoice', 'providers': 'action_einvoice_provider',
}
# how a status reads at a glance: good, waiting, bad, or nothing yet
TONES = {'accepted': 'ok', 'submitted': 'wait', 'sending': 'wait', 'attention': 'bad', 'rejected': 'bad',
         'not_sent': 'bad'}


class EInvoiceConfigPage(models.Model):
    _inherit = 'ncollection.einvoice.config'

    auto_send = fields.Boolean(
        string='Send automatically after posting',
        help="A customer invoice or credit note is prepared, officially validated and queued for the provider as soon "
        "as it is posted. What the official rules refuse is never sent: the document says why.")
    email_pdf_copy = fields.Boolean(
        string='E-mail the PDF to buyers who are not on e-invoicing',
        help="Sent once, when the provider reported the document for a buyer who cannot receive it electronically.")
    print_template = fields.Selection(
        [('electronic', 'Electronic Tax Invoice'), ('regular', "The company's regular invoice")],
        default='electronic', required=True, string='Printed copy',
        help="How an invoice with a validated e-invoice prints.")
    print_check_code = fields.Boolean(
        string='Check code (QR) on the printed copy',
        help="The official e-invoice carries no QR code (UAE Electronic Invoicing Guidelines V2.1, 5.3). This one is "
        "only on the printed copy and holds the invoice's own number, date, total and unique ID.")

    @api.model
    def _nc_page_require(self, need='view'):
        self.env['ncollection.settings.policy']._nc_require(SECTION, need)
        if not (self.env.su or self.env.user.has_group(MANAGER)):
            raise AccessError(self.env._("Only an e-invoicing manager can open these settings."))

    @api.model
    def _nc_of_company(self, create=False):
        """The current company's configuration, never one the browser names."""
        company = self.env.company
        config = self.search([('company_id', '=', company.id)], limit=1)
        return config or (self.create({'company_id': company.id}) if create else config)

    @api.model
    def nc_page_open(self):
        """The Settings menu under Accounting: the same page; somebody without the Settings app gets the record."""
        if self.env['ncollection.settings.policy']._nc_level(SECTION) != 'hidden':
            action = self.env['ncollection.business.settings'].nc_settings_entry_action()
            return {**action, 'context': {'module': 'nc_einvoicing'}}
        return self.env['ir.actions.act_window']._for_xml_id('ncollection_uae_einvoicing.action_einvoice_config')

    @api.model
    def nc_page_data(self):
        self._nc_page_require()
        env, company = self.env, self.env.company
        config = self._nc_of_company()
        partner = company.partner_id.sudo()
        selection = {name: self._fields[name]._description_selection(env)
                     for name in ('default_payment_means_code', 'print_template')}
        labels = dict(env['ncollection.einvoice']._fields['ui_status']._description_selection(env))
        recent = env['ncollection.einvoice'].search(
            [('company_id', '=', company.id), ('submission_state', '!=', 'not_submitted')], order='id desc', limit=8)
        values = {name: config[name] for name in CONFIG_FIELDS if name != 'alert_user_id'} if config else {
            'enabled': False, 'auto_send': False, 'email_pdf_copy': False, 'print_template': 'electronic',
            'print_check_code': False, 'default_payment_means_code': False}
        values['alert_user_id'] = config.alert_user_id.id
        return {
            'licensed': env['ncollection.einvoice']._nc_licensed(),
            'editable': env.su or env['ncollection.settings.policy']._nc_level(SECTION) in ('edit', 'administer'),
            'company': company.name,
            'config': values,
            'details': {name: partner[name] or '' for name in COMPANY_FIELDS},
            'reg_types': partner._fields['nc_legal_reg_type']._description_selection(env),
            'payment_means': selection['default_payment_means_code'],
            'templates': selection['print_template'],
            'users': [[user.id, user.name] for user in env['res.users'].sudo().search(
                [('share', '=', False), ('company_ids', 'in', company.id)], order='name', limit=200)],
            'unmapped_taxes': len(config.unmapped_sale_tax_ids),
            'providers': [self._nc_page_provider(provider) for provider in env['ncollection.einvoice.provider'].search(
                [('company_id', '=', company.id), ('nc_link_state', 'not in', ('archived', 'retired'))])],
            'recent': [{
                'id': record.id, 'number': record.move_id.name, 'partner': record.move_id.partner_id.display_name,
                'status': labels.get(record.ui_status, ''), 'tone': TONES.get(record.ui_status, 'mute'),
                'reason': record.transport_error or '', 'test': record.is_test_environment,
            } for record in recent],
        }

    @api.model
    def _nc_page_provider(self, provider):
        last = self.env['ncollection.einvoice.submission'].sudo().search(
            [('provider_id', '=', provider.id), ('last_attempt_at', '!=', False)],
            order='last_attempt_at desc', limit=1)
        checks = dict(provider._fields['nc_check']._description_selection(self.env))
        states = dict(provider._fields['nc_link_state']._description_selection(self.env))
        adapters = dict(provider._fields['adapter']._description_selection(self.env))
        return {
            'id': provider.id, 'name': provider.name, 'adapter': adapters.get(provider.adapter, ''),
            'environment': 'none' if not provider.adapter else 'production' if provider.nc_is_live else 'test',
            'confirmed': provider.nc_live_ok, 'in_use': provider.nc_link_state in ('active', 'draining'),
            'state': states.get(provider.nc_link_state, ''),
            'check': provider.nc_check or '', 'check_label': checks.get(provider.nc_check, ''),
            'check_error': provider.nc_check_error or '',
            'checked_at': fields.Datetime.to_string(provider.nc_checked_at) if provider.nc_checked_at else '',
            'last_sent_at': fields.Datetime.to_string(last.last_attempt_at) if last else '',
        }

    @api.model
    def nc_page_save(self, vals):
        """Save what the page changed: only the fields listed above, for the current company only."""
        self._nc_page_require('edit')
        unknown = set(vals) - set(CONFIG_FIELDS) - set(COMPANY_FIELDS)
        if unknown:
            raise UserError(self.env._("This setting cannot be changed here."))
        own = {name: vals[name] for name in CONFIG_FIELDS if name in vals}
        if own.get('alert_user_id'):
            user = self.env['res.users'].sudo().browse(int(own['alert_user_id'])).exists()
            if not user or user.share or self.env.company not in user.company_ids:
                raise UserError(self.env._("Choose a user of this company."))
        if own:
            self._nc_of_company(create=True).write(own)
        details = {name: (vals[name] or '').strip() or False for name in COMPANY_FIELDS if name in vals}
        if details:
            self.env.company.partner_id.sudo().write(details)
        if vals:
            self.env.user._nc_audit('admin_settings_change', 'e-invoicing settings of company %s: %s' % (
                self.env.company.id, ', '.join(sorted(vals))))
        return self.nc_page_data()

    @api.model
    def nc_page_link(self, key):
        """The lists behind the page. Each has its own access rules."""
        self._nc_page_require()
        if key == 'advanced':
            action = self.env['ir.actions.act_window']._for_xml_id('ncollection_uae_einvoicing.action_einvoice_config')
            return {**action, 'views': [[False, 'form']], 'res_id': self._nc_of_company(create=True).id}
        if key == 'new_provider':
            action = self.env['ir.actions.act_window']._for_xml_id(
                'ncollection_uae_einvoicing.action_einvoice_provider')
            return {**action, 'views': [[False, 'form']], 'res_id': False}
        if key not in LINKS:
            raise UserError(self.env._("This setting cannot be changed here."))
        return self.env['ir.actions.actions']._for_xml_id('ncollection_uae_einvoicing.%s' % LINKS[key])

    @api.model
    def nc_page_preview(self):
        """The printed copy of the newest e-invoice that passed the official validation: the real PDF, not a sample."""
        self._nc_page_require()
        record = self.env['ncollection.einvoice'].search(
            [('company_id', '=', self.env.company.id), ('local_state', '=', 'validated'),
             ('move_id.state', '=', 'posted')], order='id desc', limit=1)
        if not record:
            raise UserError(self.env._(
                "There is no validated e-invoice to show yet. Post an invoice and validate it."))
        move = record.move_id
        return move._nc_print_report().with_context(**move._nc_print_context(), nc_print_in_tab=True).report_action(
            move.id, config=False)

    @api.model
    def _nc_means_name(self, code):
        return codelists.load('payment_means').rows.get(code, {}).get('name', '') if code else ''
