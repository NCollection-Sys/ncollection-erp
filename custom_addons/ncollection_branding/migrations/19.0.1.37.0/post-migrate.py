# -*- coding: utf-8 -*-
"""The brand's palette is petrol and saffron. A colour that is still an old default (ours, or the framework vendor's
purple on the e-mail button) was never chosen by anyone, so it becomes the new default; every colour somebody chose
stays exactly as it is."""
from odoo import SUPERUSER_ID, api

NEW = '#0D7FA5'
OLD = {
    'res_company': {'nc_primary_color': '#1F5F8F', 'nc_secondary_color': '#2D7AB7',
                    'email_secondary_color': '#1F5F8F'},
    'ncollection_product_branding': {'primary_color': '#1F5F8F', 'secondary_color': '#2D7AB7'},
}


def migrate(cr, version):
    for table, columns in OLD.items():
        for column, old in columns.items():
            # both names are constants of this file, never data
            cr.execute('UPDATE %s SET %s = %%s WHERE upper(%s) = %%s' % (table, column, column), (NEW, old))
    env = api.Environment(cr, SUPERUSER_ID, {})
    companies = env['res.company'].with_context(active_test=False).search(
        [('email_secondary_color', '=ilike', '#875A7B')])
    if companies:
        companies.write({'email_secondary_color': env['ncollection.product.branding'].nc_brand()['primary_color']})
