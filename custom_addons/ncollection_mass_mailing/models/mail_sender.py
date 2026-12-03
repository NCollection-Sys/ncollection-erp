# -*- coding: utf-8 -*-
"""Sending configurations: choose WHICH configured outgoing server sends a mailing / an individual e-mail.

A sending configuration is ONE of the workspace's own active outgoing mail servers (``ir.mail_server``, Odoo's own)
together with the address it may send as: its ``from_filter`` when that is a full address, else its SMTP login when
that is an address. The configuration is identified by the SERVER, never by the address: two servers that send as the
same address are two configurations, both offered, told apart by the server's name
("sales@example.com — Server A"; the server id is added when two names are equal). No host is shown to mailing users.

Choosing a configuration sets BOTH the server the message leaves through (``mail_server_id``) and its From
(``email_from``): changing only the visible From while another server sends was the defect to avoid. A configuration
that is not one of these is refused on the server (no From spoofing), whatever the client sends. A mailing whose
configuration disappeared (server archived or deleted) is NOT sent through another server: the queue stops it, returns
it to draft and posts the reason on it.

Servers are read through sudo because ``ir.mail_server`` is administrator-only; only the id, name, host and address
are used, never a host, a login or a password.
"""
import logging

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import email_normalize

_logger = logging.getLogger(__name__)

# one tenant = one database: the workspace's default sending configuration (key ``srv_<server id>``)
DEFAULT_SENDER_PARAM = 'ncollection_mass_mailing.default_sender_key'
SERVER_ADMINS = 'ncollection_core.group_tenant_admin,base.group_system'
SUMMARY_LIMIT = 50                                     # servers listed in the settings summary (the list shows all)


class MailSender(models.AbstractModel):
    _name = 'ncollection.mail.sender'
    _description = 'Outgoing sending configurations'

    @api.model
    def _nc_identities(self):
        """[(key, server_id, address, label)] of the workspace's usable sending configurations, stable order.
        One entry per SERVER: the same address on two servers gives two entries."""
        out = []
        servers = self.env['ir.mail_server'].sudo().search([('active', '=', True)], order='sequence, id')
        for server in servers:
            address = email_normalize(server.from_filter or '') or email_normalize(server.smtp_user or '')
            if not address:
                continue
            out.append(['srv_%d' % server.id, server.id, address, '%s — %s' % (address, server.name)])
        labels = [entry[3] for entry in out]
        for entry in out:                                     # never two identical labels: the server id decides
            if labels.count(entry[3]) > 1:
                entry[3] = '%s (#%d)' % (entry[3], entry[1])
        return [tuple(entry) for entry in out]

    @api.model
    def _nc_selection(self):
        return [(key, label) for key, _sid, _address, label in self._nc_identities()]

    @api.model
    def _nc_resolve(self, key):
        """(server_id, address) for a configuration key, or raise: only real configurations pass."""
        for ident_key, server_id, address, _label in self._nc_identities():
            if ident_key == key:
                return server_id, address
        raise ValidationError(self.env._("This sending configuration is not one of the workspace's active outgoing "
                                         "mail servers."))

    @api.model
    def _nc_default_key(self):
        key = self.env['ir.config_parameter'].sudo().get_param(DEFAULT_SENDER_PARAM)
        if key and key in {ident[0] for ident in self._nc_identities()}:
            return key
        return False


class ResConfigSettingsDefaultSender(models.TransientModel):
    _inherit = 'res.config.settings'

    nc_default_sender = fields.Selection(selection=lambda self: self.env['ncollection.mail.sender']._nc_selection(),
                                         string='Default Sending Configuration')

    # administrators only, as the block that shows them (Rule 4: mirrored here, not only in the view)
    nc_outgoing_server_summary = fields.Text(string='Outgoing servers', readonly=True, groups=SERVER_ADMINS)
    nc_incoming_server_summary = fields.Text(string='Incoming servers', readonly=True, groups=SERVER_ADMINS)

    @api.model
    def _nc_server_summaries(self):
        """One line per server of this workspace, for the Email Marketing settings: name, address, host, port,
        security, state and the last connection test. Never a login or a password."""
        out_lines = []
        servers = self.env['ir.mail_server'].sudo().with_context(active_test=False)
        for srv in servers.search([], order='sequence, id', limit=SUMMARY_LIMIT):
            address = email_normalize(srv.from_filter or '') or email_normalize(srv.smtp_user or '') or (
                srv.from_filter or self.env._('no sender address'))
            test = {'ok': self.env._('connection OK'), 'failed': self.env._('connection FAILED')}.get(
                srv.nc_test_state, self.env._('not tested'))
            when = (' %s' % fields.Datetime.to_string(srv.nc_test_date)) if srv.nc_test_date else ''
            out_lines.append('%s%s — %s — %s:%s (%s) — %s%s' % (
                '' if srv.active else '[%s] ' % self.env._('archived'), srv.name, address, srv.smtp_host or '',
                srv.smtp_port or '', srv.smtp_encryption or 'none', test, when))
        in_lines = []
        if 'fetchmail.server' in self.env:
            states = dict(self.env['fetchmail.server']._fields['state']._description_selection(self.env))
            fetchers = self.env['fetchmail.server'].sudo().with_context(active_test=False)
            for srv in fetchers.search([], order='priority, id', limit=SUMMARY_LIMIT):
                in_lines.append('%s%s — %s:%s (%s) — %s' % (
                    '' if srv.active else '[%s] ' % self.env._('archived'), srv.name, srv.server or '',
                    srv.port or '', srv.server_type, states.get(srv.state, srv.state)))
        return ('\n'.join(out_lines) or self.env._('No outgoing server yet: add one to send e-mails.'),
                '\n'.join(in_lines) or self.env._('No incoming server yet: add one to receive replies.'))

    @api.model
    def get_values(self):
        res = super().get_values()
        res['nc_default_sender'] = self.env['ncollection.mail.sender']._nc_default_key()
        if any(self.env.user.has_group(g) for g in SERVER_ADMINS.split(',')):
            res['nc_outgoing_server_summary'], res['nc_incoming_server_summary'] = self._nc_server_summaries()
        return res

    def action_nc_new_outgoing_server(self):
        self.env['ir.mail_server'].check_access('create')
        return {'type': 'ir.actions.act_window', 'res_model': 'ir.mail_server', 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'current', 'name': self.env._('Outgoing Email Server')}

    def action_nc_new_incoming_server(self):
        self.env['fetchmail.server'].check_access('create')
        return {'type': 'ir.actions.act_window', 'res_model': 'fetchmail.server', 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'current', 'name': self.env._('Incoming Email Server')}

    def set_values(self):
        res = super().set_values()
        if self.nc_default_sender:
            self.env['ncollection.mail.sender']._nc_resolve(self.nc_default_sender)
        self.env['ir.config_parameter'].sudo().set_param(DEFAULT_SENDER_PARAM, self.nc_default_sender or False)
        return res


class MailingSender(models.Model):
    _inherit = 'mailing.mailing'

    nc_sender = fields.Selection(selection=lambda self: self.env['ncollection.mail.sender']._nc_selection(),
                                 string='Send From', default=lambda self: self.env['ncollection.mail.sender']
                                 ._nc_default_key(), copy=True,
                                 help="The sending configuration (outgoing server and address) this mailing leaves "
                                      "through: it sets both the From address and the server. Empty: Odoo's own "
                                      "server choice.")

    @api.model
    def _nc_apply_sender(self, vals):
        if vals.get('nc_sender'):
            server_id, address = self.env['ncollection.mail.sender']._nc_resolve(vals['nc_sender'])
            vals = dict(vals, mail_server_id=server_id, email_from=address)
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        default = self.env['ncollection.mail.sender']._nc_default_key()
        prepared = []
        for vals in vals_list:
            if (default and 'nc_sender' not in vals and not vals.get('mail_server_id')
                    and vals.get('mailing_type', 'mail') == 'mail'):
                vals = dict(vals, nc_sender=default)     # the workspace default: server AND From, never From alone
            prepared.append(self._nc_apply_sender(vals))
        return super().create(prepared)

    def write(self, vals):
        return super().write(self._nc_apply_sender(vals))

    def copy_data(self, default=None):
        vals_list = super().copy_data(default)
        valid = {ident[0] for ident in self.env['ncollection.mail.sender']._nc_identities()}
        for vals in vals_list:
            if vals.get('nc_sender') and vals['nc_sender'] not in valid:
                vals['nc_sender'] = False                # a vanished configuration is not copied
        return vals_list

    def _nc_sender_unavailable(self):
        """The mailings whose chosen configuration is no longer an active outgoing server, or no longer the server
        the mailing is bound to: they must not leave through anything else."""
        valid = {key: server_id for key, server_id, _a, _l in self.env['ncollection.mail.sender']._nc_identities()}
        return self.filtered(lambda m: m.mailing_type == 'mail' and m.nc_sender
                             and valid.get(m.nc_sender) != m.mail_server_id.id)

    def _action_send_mail(self, res_ids=None):
        # "Send now", "Send to selected" and the queue (cron) all arrive here
        blocked = self._nc_sender_unavailable()
        for mailing in blocked:
            _logger.warning("mailing %s not sent: its sending configuration %s is unavailable", mailing.id,
                            mailing.nc_sender)
            mailing.sudo().write({'state': 'draft', 'schedule_date': False})
            mailing.sudo().message_post(body=self.env._(
                "Not sent: its sending configuration is no longer an active outgoing mail server. Choose another "
                "\"Send From\" and send it again. No other server was used."))
        rest = self - blocked
        return super(MailingSender, rest)._action_send_mail(res_ids=res_ids) if rest else True
