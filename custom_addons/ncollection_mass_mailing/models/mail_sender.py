# -*- coding: utf-8 -*-
"""Requirement 07 (after cc4d89f0): choose WHICH configured mailbox sends a mailing / an individual e-mail.

A sender identity is one of the workspace's own active outgoing mail servers (``ir.mail_server``, Odoo's own) and the
address it may send as: its ``from_filter`` when that is a full address, else its SMTP login when that is an address.
Choosing a sender sets BOTH the server the message leaves through (``mail_server_id``) and its From
(``email_from``): changing only the visible From while another server sends was the defect to avoid. A sender that is
not one of these identities is refused on the server (no From spoofing), whatever the client sends.

Servers are read through sudo because ``ir.mail_server`` is administrator-only; only the id, name and address are
ever returned, never a host, a login or a password.
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import email_normalize

# one tenant = one database: the workspace's default sending mailbox
DEFAULT_SENDER_PARAM = 'ncollection_mass_mailing.default_sender_key'


class MailSender(models.AbstractModel):
    _name = 'ncollection.mail.sender'
    _description = 'Outgoing sender identities'

    @api.model
    def _nc_identities(self):
        """[(key, server_id, address, label)] of the workspace's usable senders, stable order."""
        out = []
        servers = self.env['ir.mail_server'].sudo().search([('active', '=', True)], order='sequence, id')
        for server in servers:
            address = email_normalize(server.from_filter or '') or email_normalize(server.smtp_user or '')
            if not address:
                continue
            out.append(('srv_%d' % server.id, server.id, address, '%s <%s>' % (server.name, address)))
        return out

    @api.model
    def _nc_selection(self):
        return [(key, label) for key, _sid, _address, label in self._nc_identities()]

    @api.model
    def _nc_resolve(self, key):
        """(server_id, address) for a sender key, or raise: only real identities pass."""
        for ident_key, server_id, address, _label in self._nc_identities():
            if ident_key == key:
                return server_id, address
        raise ValidationError(self.env._("This sender is not one of the workspace's outgoing mailboxes."))

    @api.model
    def _nc_default_key(self):
        key = self.env['ir.config_parameter'].sudo().get_param(DEFAULT_SENDER_PARAM)
        if key and key in {ident[0] for ident in self._nc_identities()}:
            return key
        return False



class ResConfigSettingsDefaultSender(models.TransientModel):
    _inherit = 'res.config.settings'

    nc_default_sender = fields.Selection(selection=lambda self: self.env['ncollection.mail.sender']._nc_selection(),
                                         string='Default Sending Email')

    @api.model
    def get_values(self):
        res = super().get_values()
        res['nc_default_sender'] = self.env['ncollection.mail.sender']._nc_default_key()
        return res

    def set_values(self):
        super().set_values()
        if self.nc_default_sender:
            self.env['ncollection.mail.sender']._nc_resolve(self.nc_default_sender)
        self.env['ir.config_parameter'].sudo().set_param(DEFAULT_SENDER_PARAM, self.nc_default_sender or False)


class MailingSender(models.Model):
    _inherit = 'mailing.mailing'

    nc_sender = fields.Selection(selection=lambda self: self.env['ncollection.mail.sender']._nc_selection(),
                                 string='Send From', default=lambda self: self.env['ncollection.mail.sender']
                                 ._nc_default_key(), copy=True,
                                 help="The mailbox this mailing leaves from: it sets both the From address and the "
                                      "outgoing server. Empty: the workspace's default sending.")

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


class MailComposerSender(models.TransientModel):
    _inherit = 'mail.compose.message'

    nc_sender = fields.Selection(selection=lambda self: self.env['ncollection.mail.sender']._nc_selection(),
                                 string='Send From',
                                 default=lambda self: self.env['ncollection.mail.sender']._nc_default_key())

    @api.onchange('nc_sender')
    def _onchange_nc_sender(self):
        if self.nc_sender:
            server_id, address = self.env['ncollection.mail.sender']._nc_resolve(self.nc_sender)
            self.email_from = address
            self.mail_server_id = server_id

    def _action_send_mail(self, auto_commit=False):
        for composer in self.filtered('nc_sender'):
            server_id, address = self.env['ncollection.mail.sender']._nc_resolve(composer.nc_sender)
            composer.write({'email_from': address, 'mail_server_id': server_id})
        return super()._action_send_mail(auto_commit=auto_commit)
