# -*- coding: utf-8 -*-
"""A test account has no customers, so this writes the message one would send, in Meta's own form."""
import time
import uuid

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.phone import wa_number


class WhatsappSimulate(models.TransientModel):
    _name = 'ncollection.whatsapp.simulate'
    _description = 'Simulate a WhatsApp Message'

    account_id = fields.Many2one('ncollection.whatsapp.account', required=True, readonly=True)
    partner_id = fields.Many2one('res.partner', string='From Contact')
    number = fields.Char(string='Phone Number', compute='_compute_number', store=True, readonly=False,
                         precompute=True, required=True)
    name = fields.Char(string="Customer's Name", compute='_compute_number', store=True, readonly=False,
                       precompute=True)
    text = fields.Text(string='Message', required=True, default=lambda self: self.env._("Hello, I have a question"))

    @api.depends('partner_id')
    def _compute_number(self):
        for wizard in self:
            partner = wizard.partner_id
            number = wa_number(self.env, partner.nc_whatsapp or partner.phone, partner.country_id)
            wizard.number = number or wizard.number
            wizard.name = partner.name or wizard.name

    def action_receive(self):
        self.ensure_one()
        account = self.account_id
        account._nc_check_admin()
        if account.mode != 'test':
            raise UserError(self.env._("Only a test account can simulate a customer's message."))
        number = wa_number(self.env, self.number, self.partner_id.country_id)
        if not number:
            raise UserError(self.env._("%s is not a phone number in the international format.", self.number))
        digits = number.lstrip('+')
        message = {'from': digits, 'id': f'wamid.test.{uuid.uuid4().hex}', 'timestamp': str(int(time.time())),
                   'type': 'text', 'text': {'body': self.text}}
        last = account.sudo()._nc_last_sent(number)
        if last.msg_uid and last.mail_message_id.model != 'discuss.channel':
            message['context'] = {'id': last.msg_uid}
        account.sudo()._nc_receive_change(account.sudo(), 'messages', {
            'contacts': [{'wa_id': digits, 'profile': {'name': self.name or number}}], 'messages': [message]})
        channel = self.env['discuss.channel'].sudo().search([
            ('nc_wa_account_id', '=', account.id), ('nc_wa_number', '=', number)], limit=1)
        if self.env.user.partner_id in channel.channel_member_ids.partner_id:
            return {'type': 'ir.actions.client', 'tag': 'mail.action_discuss', 'context': {'active_id': channel.id},
                    'params': {'active_id': channel.id}}
        return account._nc_toast(self.env._("Received. The conversation is open for: %s", ', '.join(
            channel.channel_member_ids.partner_id.mapped('name'))))
