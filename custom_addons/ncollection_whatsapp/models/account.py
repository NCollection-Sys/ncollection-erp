# -*- coding: utf-8 -*-
"""A WhatsApp number of the company: its Meta identifiers, its two secrets, and who is told about new conversations.

The access token and the application secret live in a model nobody has access to. The form can only set them; it shows
whether they are there, never what they are."""
import logging
import secrets as random_secrets

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from ..lib.graph import DEFAULT_VERSION, Graph, GraphError, TestGraph

_logger = logging.getLogger(__name__)

WEBHOOK_PATH = '/whatsapp/webhook'


class WhatsappSecret(models.Model):
    _name = 'ncollection.whatsapp.secret'
    _description = 'WhatsApp Account Secrets'       # no access line on purpose: superuser code only
    _rec_name = 'account_id'

    account_id = fields.Many2one('ncollection.whatsapp.account', required=True, ondelete='cascade', index=True)
    access_token = fields.Char()
    app_secret = fields.Char()

    _account_unique = models.Constraint('UNIQUE(account_id)', "An account has one set of secrets.")


class WhatsappAccount(models.Model):
    _name = 'ncollection.whatsapp.account'
    _description = 'WhatsApp Business Account'
    _inherit = ['mail.thread']
    _order = 'sequence, id'

    name = fields.Char(required=True, tracking=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, tracking=True)
    mode = fields.Selection([('test', 'Test (nothing leaves the system)'), ('live', 'Live (Meta)')],
                            string='Connection', required=True, default='test', tracking=True,
                            help="Test: templates are approved at once and messages are only simulated, so everything "
                                 "can be tried without a Meta account. Live: real messages, charged by Meta.")
    company_ids = fields.Many2many('res.company', string='Allowed Companies',
                                   default=lambda self: self.env.company)
    app_uid = fields.Char(string='App ID', tracking=True)
    phone_uid = fields.Char(string='Phone Number ID', tracking=True)
    account_uid = fields.Char(string='WhatsApp Business Account ID', tracking=True)
    access_token = fields.Char(string='Access Token', compute='_compute_secrets', inverse='_inverse_access_token',
                               groups='ncollection_whatsapp.group_admin')
    app_secret = fields.Char(string='App Secret', compute='_compute_secrets', inverse='_inverse_app_secret',
                             groups='ncollection_whatsapp.group_admin')
    has_access_token = fields.Boolean(compute='_compute_secrets')
    has_app_secret = fields.Boolean(compute='_compute_secrets')
    phone_number = fields.Char(string='Phone Number', copy=False)
    verified_name = fields.Char(string='Displayed Name', readonly=True, copy=False)
    quality = fields.Selection([('none', 'Unknown'), ('red', 'Red'), ('yellow', 'Yellow'), ('green', 'Green')],
                               default='none', readonly=True, copy=False)
    callback_url = fields.Char(string='Callback URL', compute='_compute_callback_url')
    webhook_verify_token = fields.Char(string='Webhook Verify Token', copy=False, readonly=True,
                                       default=lambda self: random_secrets.token_urlsafe(12),
                                       groups='ncollection_whatsapp.group_admin')
    webhook_checked = fields.Datetime(string='Webhook Confirmed On', readonly=True, copy=False)
    last_received = fields.Datetime(string='Last Update Received', readonly=True, copy=False)
    webhook_subscribed = fields.Boolean(readonly=True, copy=False)
    phone_registered = fields.Boolean(readonly=True, copy=False)
    notify_user_ids = fields.Many2many(
        'res.users', string='Default Users', required=True, domain=[('share', '=', False)],
        default=lambda self: self.env.user,
        help="Told about a customer who writes when nobody of the team sent them a message in the last 15 days.")
    state = fields.Selection([('disconnected', 'Not Connected'), ('connected', 'Connected')], readonly=True,
                             default='disconnected', copy=False, tracking=True)
    template_count = fields.Integer(compute='_compute_counts')
    blocklist_count = fields.Integer(compute='_compute_counts')

    _phone_uid_unique = models.UniqueIndex("(phone_uid) WHERE phone_uid IS NOT NULL AND phone_uid != ''",
                                           "This Phone Number ID is already used by another account.")

    # ------------------------------------------------------------ secrets
    def _nc_secret(self, create=False):
        self.ensure_one()
        Secret = self.env['ncollection.whatsapp.secret'].sudo()
        return Secret.search([('account_id', '=', self.id)], limit=1) or (
            create and Secret.create({'account_id': self.id})) or Secret

    def _compute_secrets(self):
        found = {s.account_id.id: s for s in self.env['ncollection.whatsapp.secret'].sudo().search(
            [('account_id', 'in', self._origin.ids)])}
        for account in self:
            secret = found.get(account._origin.id)
            account.has_access_token = bool(secret and secret.access_token)
            account.has_app_secret = bool(secret and secret.app_secret)
            account.access_token = account.app_secret = False       # write-only: never sent to a browser

    def _inverse_access_token(self):
        self._nc_set_secret('access_token')

    def _inverse_app_secret(self):
        self._nc_set_secret('app_secret')

    def _nc_set_secret(self, field):
        for account in self:
            value = (account[field] or '').strip()
            if value:
                account._nc_secret(create=True)[field] = value
                if account.state == 'connected' and account.mode == 'live':
                    account.state = 'disconnected'

    def _compute_callback_url(self):
        for account in self:
            account.callback_url = account.get_base_url().rstrip('/') + WEBHOOK_PATH

    def _compute_counts(self):
        def counts(model):
            return {account.id: count for account, count in self.env[model].with_context(
                active_test=True)._read_group([('account_id', 'in', self.ids)], ['account_id'], ['__count'])}
        templates, blocked = counts('ncollection.whatsapp.template'), counts('ncollection.whatsapp.blocklist')
        for account in self:
            account.template_count, account.blocklist_count = templates.get(account.id, 0), blocked.get(account.id, 0)

    @api.constrains('notify_user_ids')
    def _check_notify_users(self):
        for account in self:
            if not account.notify_user_ids:
                raise ValidationError(self.env._("Choose at least one user to be told about new messages."))
            if account.notify_user_ids.filtered('share'):
                raise ValidationError(self.env._("Only people of your team can be told about new messages."))

    @api.model_create_multi
    def create(self, vals_list):
        accounts = super().create(vals_list)
        # the ready templates wait for the first account
        waiting = self.env['ncollection.whatsapp.template'].sudo().search(
            [('account_id', '=', False), ('status', '=', 'draft')])
        if waiting and accounts:
            waiting.account_id = accounts[0]
        return accounts

    def write(self, vals):
        moved = {'mode', 'phone_uid', 'account_uid', 'app_uid'} & set(vals)
        if 'mode' in vals:
            for account in self.filtered(lambda a: a.mode != vals['mode']):
                # a template approved in a test is not approved by Meta, and the reverse
                account.env['ncollection.whatsapp.template'].sudo().with_context(active_test=False).search(
                    [('account_id', '=', account.id)])._nc_forget_approval()
        result = super().write(vals)
        if moved and 'state' not in vals:
            self.filtered(lambda a: a.state == 'connected').write({
                'state': 'disconnected', 'webhook_subscribed': False, 'phone_registered': False})
        return result

    # ------------------------------------------------------------ client
    @api.model
    def _nc_licensed(self):
        return 'ncollection_whatsapp' not in self.env['ir.ui.menu']._ncollection_unlicensed_natives()

    @api.model
    def _nc_check_licence(self):
        if not self._nc_licensed():
            raise AccessError(self.env._("WhatsApp is not part of this workspace's plan."))

    def _nc_client(self):
        """The door to Meta (or its stand-in). Superuser code only: it holds the token."""
        self.ensure_one()
        self._nc_check_licence()
        account = self.sudo()
        secret = account._nc_secret()
        version = account.env['ir.config_parameter'].get_param('ncollection_whatsapp.graph_version') or DEFAULT_VERSION
        kind = TestGraph if account.mode == 'test' else Graph
        return kind(secret.access_token, account.phone_uid, account.account_uid, account.app_uid,
                    secret.app_secret, version)

    @api.model
    def _nc_for_company(self, company=None):
        """The account a company sends with: the first one it is allowed to use."""
        company = company or self.env.company
        return self.sudo().search(['|', ('company_ids', '=', False), ('company_ids', 'in', company.ids)], limit=1)

    def _nc_error(self, error):
        """The reason in the user's words, with Meta's own sentence."""
        texts = {
            'account': self.env._("Meta refused the account"),
            'template': self.env._("Meta refused the template"),
            'phone': self.env._("This number cannot receive the message"),
            'blocked': self.env._("The customer does not accept these messages"),
            'window': self.env._("More than 24 hours since the customer's last message"),
            'rate': self.env._("Meta's sending limit is reached; it is tried again later"),
            'temporary': self.env._("Meta is not available for the moment"),
            'network': self.env._("The connection to Meta failed"),
        }
        text = texts.get(error.kind, self.env._("Meta refused the request"))
        code = f' ({error.code})' if error.code else ''
        return f'{text}{code}: {error}'

    # ------------------------------------------------------------ buttons
    def _nc_check_admin(self):
        self.check_access('write')
        self._nc_check_licence()

    def _nc_check_complete(self):
        self.ensure_one()
        if self.mode == 'test':
            return
        labels = {name: self._fields[name]._description_string(self.env) for name in (
            'app_uid', 'phone_uid', 'account_uid', 'access_token', 'app_secret')}
        missing = [labels[name] for name in ('app_uid', 'phone_uid', 'account_uid') if not self[name]]
        missing += [labels[name] for name in ('access_token', 'app_secret') if not self['has_' + name]]
        if missing:
            raise UserError(self.env._("Fill in first: %s", ', '.join(missing)))

    def action_test_connection(self):
        self.ensure_one()
        self._nc_check_admin()
        self._nc_check_complete()
        client = self._nc_client()
        try:
            phone = client.phone()
            client.account()
            if not client.subscribed():
                client.subscribe()
        except GraphError as error:
            self.state = 'disconnected'
            raise UserError(self._nc_error(error)) from error
        self._nc_apply_phone(phone)
        self.write({'state': 'connected', 'webhook_subscribed': True})
        return self._nc_toast(self.env._("The test account is ready. Nothing leaves the system.")
                              if client.test else self.env._("The account is connected."))

    def _nc_apply_phone(self, phone):
        quality = (phone.get('quality_rating') or '').lower()
        values = {'quality': quality if quality in ('red', 'yellow', 'green') else 'none',
                  'verified_name': phone.get('verified_name') or False}
        if phone.get('display_phone_number'):
            values['phone_number'] = phone['display_phone_number']
        self.write(values)

    def _nc_toast(self, message, kind='success'):
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'type': kind, 'message': message,
                           'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def action_new_verify_token(self):
        self._nc_check_admin()
        for account in self:
            account.write({'webhook_verify_token': random_secrets.token_urlsafe(12), 'webhook_checked': False})

    def action_sync_templates(self):
        self.ensure_one()
        self._nc_check_admin()
        self._nc_check_complete()
        try:
            created, updated = self._nc_sync_templates()
        except GraphError as error:
            raise UserError(self._nc_error(error)) from error
        return self._nc_toast(self.env._("Templates: %(new)s new, %(updated)s updated.", new=created, updated=updated))

    def _nc_sync_templates(self):
        self.ensure_one()
        Template = self.env['ncollection.whatsapp.template'].sudo().with_context(active_test=False)
        created = updated = 0
        seen = set()
        for data in self._nc_client().templates():
            if not data.get('id') or not data.get('name'):
                continue
            seen.add(str(data['id']))
            template = Template.search([('account_id', '=', self.id), '|', ('template_uid', '=', str(data['id'])),
                                        '&', ('template_name', '=', data['name']),
                                        ('lang_code', '=', data.get('language'))], limit=1)
            if template:
                template._nc_update_from_meta(data)
                updated += 1
            elif Template._nc_create_from_meta(self, data):
                created += 1
        if self.mode == 'live':
            gone = Template.search([('account_id', '=', self.id), ('template_uid', '!=', False),
                                    ('template_uid', 'not in', list(seen)), ('status', '!=', 'deleted')])
            gone.write({'status': 'deleted'})
        return created, updated

    def action_open_templates(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('ncollection_whatsapp.action_template')
        return {**action, 'domain': [('account_id', '=', self.id)], 'context': {'default_account_id': self.id}}

    def action_open_blocklist(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('ncollection_whatsapp.action_blocklist')
        return {**action, 'domain': [('account_id', '=', self.id)], 'context': {'default_account_id': self.id}}

    def _nc_open_wizard(self, model, title):
        self.ensure_one()
        self._nc_check_admin()
        return {'type': 'ir.actions.act_window', 'name': title, 'res_model': model, 'view_mode': 'form',
                'target': 'new', 'context': {'default_account_id': self.id}}

    def action_register_phone(self):
        return self._nc_open_wizard('ncollection.whatsapp.register.phone', self.env._("Register the Phone Number"))

    def action_simulate_incoming(self):
        if self.mode != 'test':
            raise UserError(self.env._("Only a test account can simulate a customer's message."))
        return self._nc_open_wizard('ncollection.whatsapp.simulate', self.env._("Simulate a Customer's Message"))

    @api.model
    def _cron_refresh(self):
        """Once a day: the number's quality and the templates' status, in case an update of Meta was missed."""
        if not self._nc_licensed():
            return
        for account in self.search([('mode', '=', 'live'), ('state', '=', 'connected')]):
            try:
                account._nc_apply_phone(account._nc_client().phone())
                account._nc_sync_templates()
            except GraphError as error:
                _logger.warning("whatsapp: account %s could not be refreshed (%s)", account.id,
                                error.code or error.kind)
                if error.kind == 'account':
                    account.state = 'disconnected'
                    account.message_post(body=account._nc_error(error))
            self.env['ir.cron']._commit_progress(1)
