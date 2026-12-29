# -*- coding: utf-8 -*-
from odoo import api, models


class MailThread(models.AbstractModel):
    _inherit = 'mail.thread'

    def _thread_to_store(self, store, fields, *, request_list=None):
        result = super()._thread_to_store(store, fields, request_list=request_list)
        if request_list and self._name != 'discuss.channel' and self:
            offered = self._nc_wa_offered()
            for thread in self:
                store.add(thread, {'nc_wa_offered': offered}, as_thread=True)
        return result

    @api.model
    def _nc_wa_offered(self):
        """Whether the WhatsApp button is shown: a person of the team, the plan, and a template ready for this kind of
        document. An administrator sees it as soon as there is an account, and is told what is missing."""
        if not self.env.user._is_internal() or not self.env['ncollection.whatsapp.account']._nc_licensed():
            return False
        if self.env['ncollection.whatsapp.template']._nc_can_use_on(self._name):
            return True
        return self.env.user.has_group('ncollection_whatsapp.group_admin') and bool(
            self.env['ncollection.whatsapp.account'].sudo()._nc_for_company()) and bool(
            self.env['ncollection.whatsapp.template'].search_count([('model', '=', self._name)], limit=1))

    def _get_notify_valid_parameters(self):
        return super()._get_notify_valid_parameters() | {'nc_wa_received'}

    @api.model
    def notify_cancel_by_type(self, notification_type):
        super().notify_cancel_by_type(notification_type)
        if notification_type == 'whatsapp':
            self._notify_cancel_by_type_generic('whatsapp')
        return True
