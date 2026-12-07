"""Product on Mailing Contacts: the same policy as the Contact Owner.
Linked to a contact -> the contact's product (edited here = the contact is
edited, as the user). Not linked -> its own. Stored, so the list sorts and
filters over the whole result set."""
from odoo import api, fields, models


class MailingContactProduct(models.Model):
    _inherit = 'mailing.contact'

    nc_product_id = fields.Many2one(
        'product.template', string='Product', compute='_compute_nc_product_id', inverse='_inverse_nc_product_id',
        store=True, readonly=False, index='btree_not_null', ondelete='set null')

    @api.depends('partner_id.nc_product_id')
    def _compute_nc_product_id(self):
        for contact in self:
            if contact.partner_id:
                contact.nc_product_id = contact.partner_id.nc_product_id

    def _inverse_nc_product_id(self):
        for contact in self.filtered('partner_id'):
            if contact.partner_id.nc_product_id != contact.nc_product_id:
                contact.partner_id.write({'nc_product_id': contact.nc_product_id.id})
