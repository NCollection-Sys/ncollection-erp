from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install', 'nc_contacts')
class TestMailingContactSync(TransactionCase):

    def test_owner_and_product_follow_the_linked_contact(self):
        rep = self.env['res.users'].create({'name': 'Rep', 'login': 'nc_mm_rep', 'group_ids': [(6, 0, [
            self.env.ref('base.group_user').id, self.env.ref('mass_mailing.group_mass_mailing_user').id])]})
        product = self.env['product.template'].create({'name': 'Widget'})
        partner = self.env['res.partner'].create({'name': 'Linked', 'email': 'l@example.com'})
        mc = self.env['mailing.contact'].create({'name': 'Linked', 'email': 'l@example.com', 'partner_id': partner.id})
        partner.write({'user_id': rep.id, 'nc_product_id': product.id})
        self.assertEqual((mc.nc_owner_id, mc.nc_product_id), (rep, product), 'read from the contact')
        mc.write({'nc_owner_id': False, 'nc_product_id': False})
        self.assertEqual((partner.user_id.id, partner.nc_product_id.id), (False, False), 'edited = contact edited')
        own = self.env['mailing.contact'].create({'name': 'Own', 'email': 'o@example.com', 'nc_owner_id': rep.id,
                                                  'nc_product_id': product.id})
        self.assertEqual((own.nc_owner_id, own.nc_product_id), (rep, product), 'unlinked keeps its own')
        self.assertEqual(self.env['mailing.contact'].search([('nc_owner_id', '=', rep.id)]), own)
        # a plain user cannot hand an unlinked contact to someone else
        with self.assertRaises(AccessError):
            own.with_user(rep).write({'nc_owner_id': self.env.ref('base.user_admin').id})
