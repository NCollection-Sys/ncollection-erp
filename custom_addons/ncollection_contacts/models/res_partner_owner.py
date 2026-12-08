"""Contact Owner (R07) = Odoo's own ``res.partner.user_id`` ("Salesperson").

No second ownership field: every Odoo feature that already reads ``user_id``
(sales defaults, activities, CRM) keeps working, and the Mailing Contacts list
reads the same value through the linked contact.

Who may change it (server-side, not only in the view):
* a Contact Manager (``base.group_partner_manager``), or a Sales / CRM manager;
* anyone else only to take an unowned contact for themselves, or to release
  one they own. Never to give a contact to someone else.
Only active internal users of this database can be owners (one tenant = one
database, so a user of another tenant cannot even be named)."""
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

MANAGER_GROUPS = ('base.group_partner_manager', 'sales_team.group_sale_manager')


class ResPartnerOwner(models.Model):
    _inherit = 'res.partner'

    def _nc_can_manage_owners(self):
        user = self.env.user
        return self.env.su or any(user.has_group(g) for g in MANAGER_GROUPS
                                  if self.env.ref(g, raise_if_not_found=False))

    def _nc_check_owner_change(self, new_owner_id):
        if self._nc_can_manage_owners():
            return
        me = self.env.user
        for partner in self:
            current = partner.user_id
            allowed = (not current and new_owner_id in (False, me.id)) or \
                      (current == me and new_owner_id in (False, me.id))
            if not allowed:
                raise AccessError(self.env._('Only a Contact Manager can change the owner of %s.',
                                             partner.display_name))

    @api.constrains('user_id')
    def _check_nc_owner_internal(self):
        for partner in self:
            if partner.user_id and (partner.user_id.share or not partner.user_id.active):
                raise ValidationError(self.env._('The Contact Owner must be an active internal user.'))

    # create is not restricted: Odoo's own flows (CRM conversion, imports, the
    # parent's owner computed onto a new person) name the owner at creation.

    def write(self, vals):
        if 'user_id' in vals and not self.env.context.get('install_mode'):
            self._nc_check_owner_change(vals['user_id'] or False)
        return super().write(vals)


class ResPartnerOwnerAlias(models.Model):
    _inherit = 'res.partner'

    # the import / export column "Contact Owner" (writes user_id, under the same rule)
    nc_contact_owner_id = fields.Many2one(
        related='user_id', readonly=False, string='Contact Owner', domain=[('share', '=', False)])
