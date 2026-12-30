# -*- coding: utf-8 -*-
"""Light or dark, per person. The dark look is Odoo's own dark bundle (web.assets_web_dark) in the brand's colours."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.http import request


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

    @api.model
    def nc_color_scheme_styles(self, scheme):
        """The addresses of the stylesheets of a scheme, so the web client can put them in place without loading the
        page again. The same files a page load would name (ir.qweb), in the direction of the person's language."""
        if scheme not in ('light', 'dark'):
            raise ValidationError(self.env._("Choose light or dark."))
        debug = request.session.debug if request else ''
        bundle = 'web.assets_web_dark' if scheme == 'dark' else 'web.assets_web'
        return self.env['ir.qweb']._get_asset_link_urls(bundle, debug=debug)
