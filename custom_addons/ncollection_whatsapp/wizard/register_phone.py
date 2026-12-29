# -*- coding: utf-8 -*-
import re

from odoo import fields, models
from odoo.exceptions import UserError

from ..lib.graph import GraphError


class WhatsappRegisterPhone(models.TransientModel):
    _name = 'ncollection.whatsapp.register.phone'
    _description = 'Register a WhatsApp Phone Number'

    account_id = fields.Many2one('ncollection.whatsapp.account', required=True, readonly=True)
    pin = fields.Char(string='6-digit PIN', required=True, size=6,
                      help="The number's two-step verification PIN. If it has none yet, this becomes it: "
                           "keep it safe.")

    def action_register(self):
        self.ensure_one()
        account = self.account_id
        account._nc_check_admin()
        account._nc_check_complete()
        pin, self.pin = self.pin or '', '-'         # not kept
        if not re.fullmatch(r'[0-9]{6}', pin):
            raise UserError(self.env._("The PIN has six digits."))
        try:
            account._nc_client().register(pin)
        except GraphError as error:
            raise UserError(account._nc_error(error)) from error
        account.phone_registered = True
        return account._nc_toast(self.env._("The number is registered for sending and receiving."))
