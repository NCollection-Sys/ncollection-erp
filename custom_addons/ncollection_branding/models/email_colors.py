# -*- coding: utf-8 -*-
from odoo import fields, models

from .product_branding import DEFAULT_PRIMARY_COLOR


class ResCompany(models.Model):
    _inherit = 'res.company'

    # the button of the e-mails: the system's blue, not the framework vendor's purple
    email_secondary_color = fields.Char(default=DEFAULT_PRIMARY_COLOR)
