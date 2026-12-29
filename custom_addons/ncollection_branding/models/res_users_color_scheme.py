# -*- coding: utf-8 -*-
"""Light or dark, per person. The dark look is Odoo's own dark bundle (web.assets_web_dark) in the brand's colours."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResUsers(models.Model):
    _inherit = 'res.users'

    nc_color_scheme = fields.Selection([('light', 'Light'), ('dark', 'Dark')], string="Colour scheme", default='light')

    @api.model
    def nc_set_color_scheme(self, scheme):
        """Saves the choice of the person who is signed in, and of nobody else."""
        if scheme not in ('light', 'dark'):
            raise ValidationError(self.env._("Choose light or dark."))
        self.env.user.sudo().nc_color_scheme = scheme
        return scheme
