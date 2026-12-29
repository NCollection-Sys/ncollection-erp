# -*- coding: utf-8 -*-
from odoo import api, fields, models


class IrActionsServer(models.Model):
    """"Send WhatsApp" for automation rules, buttons and scheduled actions."""
    _inherit = 'ir.actions.server'

    state = fields.Selection(selection_add=[('nc_whatsapp', 'Send WhatsApp'), ('followers',)],
                             ondelete={'nc_whatsapp': 'cascade'})
    nc_wa_template_id = fields.Many2one(
        'ncollection.whatsapp.template', string='WhatsApp Template', ondelete='restrict', store=True, readonly=False,
        compute='_compute_nc_wa_template_id', domain="[('model_id', '=', model_id), ('status', '=', 'approved')]")

    def _name_depends(self):
        return [*super()._name_depends(), 'nc_wa_template_id']

    def _generate_action_name(self):
        self.ensure_one()
        if self.state == 'nc_whatsapp' and self.nc_wa_template_id:
            return self.env._("Send %s by WhatsApp", self.nc_wa_template_id.name)
        return super()._generate_action_name()

    @api.depends('state')
    def _compute_available_model_ids(self):
        ours = self.filtered(lambda action: action.state == 'nc_whatsapp')
        if ours:
            ours.available_model_ids = self.env['ir.model'].search(
                [('is_mail_thread', '=', True), ('transient', '=', False)])
        return super(IrActionsServer, self - ours)._compute_available_model_ids()

    @api.depends('model_id', 'state')
    def _compute_nc_wa_template_id(self):
        for action in self:
            if action.state != 'nc_whatsapp' or action.nc_wa_template_id.model_id != action.model_id:
                action.nc_wa_template_id = False

    @api.model
    def _warning_depends(self):
        return super()._warning_depends() + ['nc_wa_template_id']

    def _get_warning_messages(self):
        self.ensure_one()
        warnings = super()._get_warning_messages()
        if self.state == 'nc_whatsapp' and self.nc_wa_template_id and self.nc_wa_template_id.status != 'approved':
            warnings.append(self.env._("The WhatsApp template is not approved, so nothing would be sent."))
        return warnings

    def _run_action_nc_whatsapp_multi(self, eval_context=None):
        template = self.sudo().nc_wa_template_id
        records = (eval_context or {}).get('records') or (eval_context or {}).get('record')
        if not records or template.status != 'approved' or self._is_recompute():
            return False
        self.env['ncollection.whatsapp.composer']._nc_send_automatic(template, records)
        return False
