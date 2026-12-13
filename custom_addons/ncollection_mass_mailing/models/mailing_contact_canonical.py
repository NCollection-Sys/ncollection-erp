# -*- coding: utf-8 -*-
"""Directive five, R10 / R11: New and Import inside Email Marketing work on the CONTACT (res.partner) - the complete
Contacts form and the Contacts import (every standard, custom and module field, the same mapping) - with the current
mailing list pre-selected; the mailing contact is linked to it by the same rule as everywhere (never a duplicate)."""
from odoo import api, models


class MailingContactCanonical(models.Model):
    _inherit = 'mailing.contact'

    @api.model
    def _nc_current_list_id(self):
        ctx = self.env.context
        list_id = ctx.get('default_list_ids')
        if not list_id and ctx.get('active_model') == 'mailing.list':
            list_id = ctx.get('active_id')
        if isinstance(list_id, (list, tuple)):
            list_id = list_id[0] if list_id else False
        return int(list_id) if list_id else False

    def action_nc_new_full_contact(self):
        # a list header button: called on the selected rows (possibly none); the selection is not used
        list_id = self._nc_current_list_id()
        ctx = {'default_nc_mailing_list_ids': [list_id]} if list_id else {}
        return {'type': 'ir.actions.act_window', 'res_model': 'res.partner', 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'current', 'context': ctx,
                'name': self.env._('New Contact')}

    def action_nc_import_full_contacts(self):
        list_id = self._nc_current_list_id()
        ctx = {'nc_default_mailing_list_id': list_id} if list_id else {}
        return {'type': 'ir.actions.client', 'tag': 'import',
                'params': {'model': 'res.partner', 'context': ctx}}
