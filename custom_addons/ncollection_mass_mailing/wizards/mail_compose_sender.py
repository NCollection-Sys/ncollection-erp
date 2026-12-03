# -*- coding: utf-8 -*-
"""Requirement 04 / 07: the individual composer offers the workspace's sending mailboxes (models/mail_sender.py)."""
from odoo import api, fields, models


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
        # the INDIVIDUAL composer only: a mass mailing's composer carries the mailing's own server and From
        # (mailing.mailing.nc_sender); applying this field's workspace default there re-routed every mailing
        # through the default server (found by the SMTP-sink routing test, 2026-12-03)
        for composer in self.filtered(lambda c: c.nc_sender and c.composition_mode == 'comment'
                                      and not c.mass_mailing_id):
            server_id, address = self.env['ncollection.mail.sender']._nc_resolve(composer.nc_sender)
            composer.write({'email_from': address, 'mail_server_id': server_id})
        return super()._action_send_mail(auto_commit=auto_commit)
