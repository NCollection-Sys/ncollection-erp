from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def action_nc_write_email(self):
        self.ensure_one()
        return self.env['nc.mail.message'].nc_compose(partner_id=self.id)


class MailingContact(models.Model):
    _inherit = 'mailing.contact'

    def action_nc_write_email(self):
        self.ensure_one()
        partner = self.partner_id if 'partner_id' in self._fields else self.env['res.partner']
        return self.env['nc.mail.message'].nc_compose(to=self.email or '', partner_id=partner.id)
