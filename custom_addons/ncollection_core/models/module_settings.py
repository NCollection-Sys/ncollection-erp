# -*- coding: utf-8 -*-
"""Requirement 03 (after cc4d89f0): every installed app's OWN settings for the workspace's administrators.

The curated table (wizards/app_settings.py) stays for the Settings page's own sections, but it could never be
complete: every module update added settings it did not list. "All App Settings" is Odoo's own settings form
(``res.config.settings``) - so every installed module's settings appear by construction, including ones added by a
later update - opened to the workspace administrator (``group_tenant_admin``) WITHOUT ``base.group_system``:

* Reading: the form's values come from Odoo's own ``get_values``; for a workspace administrator they are read with
  elevated rights (several settings live on technical models only an administrator may read), values only.
* Saving: the server compares the submitted values with the current ones and REFUSES, naming each one, any change to
    - an app switch (``module_*``): installing / removing apps is the platform subscription's decision;
    - a platform-protected setting (PROTECTED below): the address the system answers on, open self-signup (seat
      limits), multi-company, profiling.
  Only then is Odoo's own ``execute`` run (elevated, as Settings always runs for an administrator), so every other
  setting saves, reloads and takes effect exactly as in Odoo.
* Outgoing mail servers (``ir.mail_server``) of the workspace's own database may be managed by its administrators
  (Requirement 07), never on a loopback / private / internal host: a tenant cannot reach the platform's network.
One tenant = one database: nothing here reaches another tenant.
"""
import ipaddress
import socket

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

TENANT_ADMIN = 'ncollection_core.group_tenant_admin'
# settings the platform keeps (field name on res.config.settings)
PROTECTED = frozenset({
    'web_base_url', 'auth_signup_uninvited', 'group_multi_company', 'profiling_enabled_until',
    'auth_signup_reset_password',
    # the accounting localization: changing it INSTALLS an l10n_* module (the platform's decision, like module_*)
    'chart_template',
})
INTERNAL_HOSTS = frozenset({'db', 'odoo', 'nginx', 'localhost', 'postgres', 'redis', 'provisioning-runner'})


def is_app_switch(name):
    """A setting that INSTALLS a module when switched on: Odoo's module_* and the shop-level pos_module_* (Point of
    Sale: restaurant, discounts, SMS... installed by pos.config._check_modules_to_install)."""
    return name.startswith(('module_', 'pos_module_'))


def _is_delegated_admin(env):
    return not env.su and not env.user.has_group('base.group_system') and env.user.has_group(TENANT_ADMIN)


def _user_is_delegated(env):
    """The REAL user (unchanged under sudo, as constraints run) is a workspace administrator, not a system admin."""
    user = env.user
    return not user._is_superuser() and not user.has_group('base.group_system') and user.has_group(TENANT_ADMIN)


def check_public_host(env, host):
    """Raise unless ``host`` is a public internet host (a workspace administrator's mail server)."""
    name = (host or '').strip().lower().rstrip('.')
    if not name or name in INTERNAL_HOSTS or name.endswith(('.local', '.internal', '.localhost', '.lan')):
        raise ValidationError(env._("Use the public host name of your mail provider."))
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(name, None)}
    except OSError:
        raise ValidationError(env._("The host %s cannot be found.", name)) from None
    for address in addresses:
        ip = ipaddress.ip_address(address.split('%')[0])
        ip = getattr(ip, 'ipv4_mapped', None) or ip              # ::ffff:127.0.0.1 is 127.0.0.1
        if not ip.is_global or ip.is_multicast:                  # private, loopback, link-local, CGNAT, reserved...
            raise ValidationError(env._("The host %s is not a public mail server.", name))


class ResConfigSettingsDelegated(models.TransientModel):
    _inherit = 'res.config.settings'

    @api.model
    def default_get(self, fields_list):
        if _is_delegated_admin(self.env):
            return super(ResConfigSettingsDelegated, self.sudo()).default_get(fields_list)
        return super().default_get(fields_list)

    def onchange(self, values, field_names, fields_spec):
        # the form computes setting values (some read technical models): values only, elevated like default_get
        if _is_delegated_admin(self.env):
            return super(ResConfigSettingsDelegated, self.sudo()).onchange(values, field_names, fields_spec)
        return super().onchange(values, field_names, fields_spec)

    def web_read(self, specification):
        # the page reads the record back after every Save (web_save): values only, elevated like default_get. Without
        # it a CRM tenant's Owner could not save ANY setting (predictive_lead_scoring_fields -> ir.model.fields).
        if _is_delegated_admin(self.env):
            return super(ResConfigSettingsDelegated, self.sudo()).web_read(specification)
        return super().web_read(specification)

    @api.model
    def _nc_require_policy_edit(self):
        """Rule 4: the platform's settings policy (hidden / view / edit per section) governs this form too. The
        full form spans the business, sales, purchase and inventory sections, so a workspace administrator saves
        here only while the platform leaves ALL of them editable; otherwise the Settings app sends them to the
        curated page, whose fields follow each section's level."""
        if not full_form_editable(self.env):
            raise UserError(self.env._(
                "Your platform limits some settings of this workspace: use Settings > General Settings."))

    @api.model
    def _nc_refuse_protected(self, vals):
        """Raise, naming each one, when ``vals`` CHANGES an app switch or a platform-protected setting. Checked where
        the values arrive (create / write): Odoo writes company-related settings at creation already."""
        names = [n for n in vals if is_app_switch(n) or n in PROTECTED]
        if not names:
            return
        current = self.sudo().default_get(names)          # not delegated under sudo: Odoo's own values
        refused = [self._fields[n].string or n for n in names
                   if n in self._fields and (vals[n] or False) != (current.get(n) or False)]
        if refused:
            raise UserError(self.env._(
                "These settings are managed by the platform and were not changed: %s. Apps are added or removed "
                "with your subscription.", ', '.join(sorted(refused))))

    @api.model_create_multi
    def create(self, vals_list):
        if not _is_delegated_admin(self.env):
            return super().create(vals_list)
        if any(vals_list):
            self._nc_require_policy_edit()
        for vals in vals_list:
            self._nc_refuse_protected(vals)
        records = super(ResConfigSettingsDelegated, self.sudo()).create(vals_list)
        return records.with_env(self.env)

    def write(self, vals):
        if not _is_delegated_admin(self.env):
            return super().write(vals)
        self._nc_require_policy_edit()
        self._nc_refuse_protected(vals)
        return super(ResConfigSettingsDelegated, self.sudo()).write(vals)

    def execute(self):
        if not _is_delegated_admin(self.env):
            return super().execute()
        self._nc_require_policy_edit()
        # the values were checked when they arrived (create / write); Odoo's own save, as for an administrator
        return super(ResConfigSettingsDelegated, self.sudo()).execute()


class IrMailServerDelegated(models.Model):
    _inherit = 'ir.mail_server'

    # Odoo core restricts the SMTP credentials to base.group_system; a workspace administrator (who manages this
    # model through its ACL, never as system) then saw the "Username" authentication choice with NO inputs and every
    # send failed with "Authentication required". The credentials are opened to exactly that group, no wider.
    # The PASSWORD stays write-only for them (review of release twelve): Odoo's own field keeps base.group_system, and
    # the workspace administrator types into ``nc_smtp_pass_input``, which stores it and never reads it back - the
    # form shows only whether one is set. A stored secret is never returned over RPC or export to a tenant role.
    smtp_user = fields.Char(groups='base.group_system,ncollection_core.group_tenant_admin')
    nc_smtp_pass_input = fields.Char(
        string='Password', compute='_compute_nc_smtp_pass_input', inverse='_inverse_nc_smtp_pass_input',
        groups='ncollection_core.group_tenant_admin',
        help="Type a new password to replace the stored one. The stored password is never shown.")
    nc_smtp_pass_set = fields.Boolean(string='Password Set', compute='_compute_nc_smtp_pass_input',
                                      groups='ncollection_core.group_tenant_admin')

    def _compute_nc_smtp_pass_input(self):
        for server in self:
            server.nc_smtp_pass_input = False
            server.nc_smtp_pass_set = bool(server.sudo().smtp_pass)

    def _inverse_nc_smtp_pass_input(self):
        for server in self:
            if server.nc_smtp_pass_input:
                server.check_access('write')                  # the server's own ACL / record rules decide
                server.sudo().smtp_pass = server.nc_smtp_pass_input

    # the result of the last "Test Connection" (shown in the server list and in Email Marketing settings)
    nc_test_state = fields.Selection([('ok', 'Connected'), ('failed', 'Failed')], string='Connection Status',
                                     readonly=True, copy=False)
    nc_test_date = fields.Datetime(string='Last Tested', readonly=True, copy=False)
    nc_test_message = fields.Char(string='Last Test Result', readonly=True, copy=False)

    def _nc_record_test(self, state, message):
        if not all(isinstance(i, int) for i in self.ids) or not self.ids:
            return                                            # an unsaved form: nothing to record
        # on its own cursor: a failed test raises, and the status must survive the rollback of that request
        with self.env.registry.cursor() as cr:
            self.with_env(self.env(cr=cr, su=True)).write({
                'nc_test_state': state, 'nc_test_date': fields.Datetime.now(),
                'nc_test_message': (message or '')[:250]})

    @api.constrains('smtp_host')
    def _check_nc_public_host(self):
        if _user_is_delegated(self.env):
            for server in self:
                check_public_host(self.env, server.smtp_host)

    def test_smtp_connection(self, autodetect_max_email_size=False):
        if _user_is_delegated(self.env):
            for server in self:
                check_public_host(self.env, server.smtp_host)
        result = None
        for server in self:                                   # each server's own result, never another's
            try:
                # a delegated administrator cannot read the password the connection needs: the test runs elevated
                # on a server they may write (checked), after the public-host check above
                target = server
                if _user_is_delegated(self.env):
                    server.check_access('write')
                    target = server.sudo()
                result = super(IrMailServerDelegated, target).test_smtp_connection(
                    autodetect_max_email_size=autodetect_max_email_size)
            except Exception as error:
                server._nc_record_test('failed', str(error))
                raise
            server._nc_record_test('ok', self.env._('Connection test succeeded'))
        return result


class IrModuleDelegated(models.Model):
    _inherit = 'ir.module.module'

    def button_immediate_install(self):
        if _is_delegated_admin(self.env):
            raise AccessError(self.env._("Apps are added with your subscription."))
        return super().button_immediate_install()


FULL_FORM_SECTIONS = ('business', 'sales', 'purchase', 'inventory')


def full_form_editable(env):
    """The platform lets this user EDIT every section Odoo's full settings form spans (see _nc_require_policy_edit)."""
    policy = env['ncollection.settings.policy']
    return all(policy._nc_level(section) in ('edit', 'administer') for section in FULL_FORM_SECTIONS)
