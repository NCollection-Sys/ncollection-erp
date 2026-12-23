"""REQ-003: "Write e-mail" on a Contact / mailing contact is an ALIAS of Send Email - the same composer, the same
recipient rules and the same layout (ncollection_mass_mailing/models/individual_email.py). There is one individual
send flow; the workspace composer stays the mailbox's own New / Reply / Forward."""
from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def action_nc_write_email(self):
        self.ensure_one()
        return self.action_nc_send_email()


class MailingContact(models.Model):
    _inherit = 'mailing.contact'

    def action_nc_write_email(self):
        self.ensure_one()
        return self.action_nc_send_email()
