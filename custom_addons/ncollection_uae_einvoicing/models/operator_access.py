# -*- coding: utf-8 -*-
"""Who holds ``group_einvoice_operator`` (switch on webhooks, confirm production): a Platform Administrator who entered
the workspace, and whoever the platform names. It is not implied by any group, and a custom role can never carry it."""

from odoo import api, models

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
