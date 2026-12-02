# -*- coding: utf-8 -*-
"""Requirement 06: a workspace administrator may connect the workspace's own incoming mailbox (Odoo's incoming mail
server), never one on a loopback / private / internal host (see ncollection_core/models/module_settings.py)."""
from odoo import api, models

from odoo.addons.ncollection_core.models.module_settings import _user_is_delegated, check_public_host


class FetchmailServerDelegated(models.Model):
    _inherit = 'fetchmail.server'

    @api.constrains('server')
    def _check_nc_public_host(self):
        if _user_is_delegated(self.env):
            for server in self:
                check_public_host(self.env, server.server)

    def button_confirm_login(self):
        if _user_is_delegated(self.env):
            for server in self:
                check_public_host(self.env, server.server)
        return super().button_confirm_login()
