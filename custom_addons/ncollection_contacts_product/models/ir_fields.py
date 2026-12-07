from odoo import api, models


class IrFieldsConverterProduct(models.AbstractModel):
    _inherit = 'ir.fields.converter'

    @api.model
    def db_id_for(self, model, field, subfield, value, savepoint):
        """Product cells of contacts: code first, then exact name; never created, never guessed."""
        if (field.comodel_name != 'product.template' or subfield is not None
                or model._name not in ('res.partner', 'mailing.contact') or field.name != 'nc_product_id'):
            return super().db_id_for(model, field, subfield, value, savepoint)
        value = (value or '').strip()
        if not value:
            return False, []
        Product = self.env['product.template']
        found = Product.search([('default_code', '=ilike', value)], limit=2)
        if not found:
            found = Product.search([('name', '=ilike', value)], limit=2)
        if len(found) == 1:
            return found.id, []
        if len(found) > 1:
            raise self._format_import_error(
                ValueError,
                self.env._("The product '%(value)s' in field '%%(field)s' matches several products. "
                           "Use the product's internal reference."),
                {'value': value})
        raise self._format_import_error(
            ValueError,
            self.env._("No product '%(value)s' in field '%%(field)s'. Products are not created by a contact import: "
                       "create it in the catalogue first, or leave the cell empty."),
            {'value': value})
