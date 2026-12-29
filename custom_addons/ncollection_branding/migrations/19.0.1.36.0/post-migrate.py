# -*- coding: utf-8 -*-
"""The colour of the e-mail button: a company still on the framework vendor's default purple gets the system's primary
colour. Any other colour was somebody's choice and stays."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env['res.company'].with_context(active_test=False).search(
        [('email_secondary_color', '=ilike', '#875A7B')])
    if companies:
        companies.write({'email_secondary_color': env['ncollection.product.branding'].nc_brand()['primary_color']})
