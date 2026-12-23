# -*- coding: utf-8 -*-
"""Who holds ``group_einvoice_operator`` (switch on webhooks, confirm production): a Platform Administrator who entered
the workspace, and whoever the platform names. It is not implied by any group, and a custom role can never carry it."""

from odoo import SUPERUSER_ID, api, models
from odoo.exceptions import AccessError

from .provider_ops import OPERATOR


class PlatformEntry(models.Model):
    _inherit = 'ncollection.platform.entry'

    @api.model
    def _nc_proxy_platform_group_ids(self):
        return super()._nc_proxy_platform_group_ids() + self.env.ref(OPERATOR).ids


class Role(models.Model):
    _inherit = 'ncollection.role'

    @api.model
    def _nc_forbidden_groups(self):
        return super()._nc_forbidden_groups() | self.env.ref(OPERATOR)


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _nc_check_password_target(self):
        """Whoever sets this person's password or login could act as them: only another holder of the right may."""
        super()._nc_check_password_target()
        if self.env.su and self.env.uid == SUPERUSER_ID or self.env.user.has_group(OPERATOR):
            return
        if any(user != self.env.user and user.sudo().has_group(OPERATOR) for user in self):
            raise AccessError(self.env._("Only an e-invoicing activation administrator can do this."))
