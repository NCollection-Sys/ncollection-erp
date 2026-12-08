"""Contact Owner on Mailing Contacts (R07), one value with the contact.

Synchronisation policy (same as the other contact data):
* a mailing contact LINKED to a contact shows and edits the contact's own
  owner (``res.partner.user_id``); changing it here writes the contact, under
  the contact's ownership rule. Never two different owners for one person;
* a mailing contact NOT linked keeps its own owner, under the same rule.
Stored (computed from the contact, with an inverse) so the list can sort,
filter and group by it over the whole result set."""
from odoo import api, fields, models
from odoo.exceptions import AccessError


class MailingContactOwner(models.Model):
    _inherit = 'mailing.contact'

    nc_owner_id = fields.Many2one(
        'res.users', string='Contact Owner', compute='_compute_nc_owner_id', inverse='_inverse_nc_owner_id',
        store=True, readonly=False, index='btree_not_null', domain=[('share', '=', False)], tracking=False)
    nc_partner_favicon_state = fields.Selection(related='partner_id.nc_favicon_state', string='Website icon')

    @api.depends('partner_id.user_id')
    def _compute_nc_owner_id(self):
        for contact in self:
            if contact.partner_id:
                contact.nc_owner_id = contact.partner_id.user_id
            # not linked: keep its own value

    def _inverse_nc_owner_id(self):
        for contact in self.filtered('partner_id'):
            if contact.partner_id.user_id != contact.nc_owner_id:
                contact.partner_id.write({'user_id': contact.nc_owner_id.id})

    def write(self, vals):
        if 'nc_owner_id' in vals and not self.env.su:
            unlinked = self.filtered(lambda c: not c.partner_id)
            if unlinked and not self.env['res.partner']._nc_can_manage_owners():
                me = self.env.uid
                for contact in unlinked:
                    current = contact.nc_owner_id.id
                    if not (current in (False, me) and vals['nc_owner_id'] in (False, me)):
                        raise AccessError(self.env._('Only a Contact Manager can change the owner of %s.',
                                                     contact.display_name))
        return super().write(vals)
