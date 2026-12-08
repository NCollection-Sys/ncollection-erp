"""Product (R10): ONE primary product a contact is interested in.

One product, not a list: it is what the list shows, sorts and filters on, and
what one import cell holds. It is a real link to the tenant's own catalogue
(``product.template``, the product as sold, not a variant), restricted to the
contact's company (``check_company``). An import cell is resolved by internal
reference (code / SKU) first, then by exact name; an unknown or ambiguous value
is reported, never silently cleared, and no product is ever created by an import.
"""
from odoo import api, fields, models


class ResPartnerProduct(models.Model):
    _inherit = 'res.partner'

    nc_product_id = fields.Many2one(
        'product.template', string='Product', index='btree_not_null', check_company=True, ondelete='set null',
        help='The main product this contact is interested in.')

    @api.model
    def get_import_templates(self):
        return [{
            'label': self.env._('Import Template for Contacts'),
            'template': '/ncollection_contacts_product/static/xls/contacts_import_template.xlsx',
        }]
