# -*- coding: utf-8 -*-
"""Directive five, R10 / R11: New and Import inside Email Marketing work on the CONTACT (res.partner) - the complete
Contacts form and the Contacts import (every standard, custom and module field, the same mapping) - with the current
mailing list pre-selected; the mailing contact is linked to it by the same rule as everywhere (never a duplicate)."""
from odoo import api, fields, models


class ResPartnerMailingContact(models.Model):
    _inherit = 'res.partner'

    nc_mailing_contact_count = fields.Integer(compute='_compute_nc_mailing_contact_count',
                                              string='Mailing Contacts')

    def _compute_nc_mailing_contact_count(self):
        if not self.env['mailing.contact'].has_access('read') or not self.ids:
            self.nc_mailing_contact_count = 0
            return
        counts = dict(self.env['mailing.contact']._read_group(
            [('partner_id', 'in', self.ids)], ['partner_id'], ['__count']))
        for partner in self:
            partner.nc_mailing_contact_count = counts.get(partner, 0)

    def action_nc_open_mailing_contacts(self):
        """R03: back from the Contact to its Email Marketing record(s) - subscriptions, opt-out, blacklist, bounces,
        campaign history and Last Activity live there."""
        self.ensure_one()
        contacts = self.env['mailing.contact'].search([('partner_id', '=', self.id)])
        action = {'type': 'ir.actions.act_window', 'res_model': 'mailing.contact',
                  'name': self.env._('Email Marketing'),
                  'target': 'current', 'context': {'nc_stay_on_mailing_contact': True}}
        if len(contacts) == 1:
            return dict(action, res_id=contacts.id, views=[(False, 'form')])
        return dict(action, views=[(False, 'list'), (False, 'form')], domain=[('id', 'in', contacts.ids)])


class MailingContactCanonical(models.Model):
    _inherit = 'mailing.contact'

    nc_partner_candidate_ids = fields.Many2many('res.partner', compute='_compute_nc_partner_candidate_ids',
                                                string='Contacts with this e-mail')

    @api.depends('email_normalized', 'partner_id')
    def _compute_nc_partner_candidate_ids(self):
        for contact in self:
            contact.nc_partner_candidate_ids = False if contact.partner_id else contact._nc_partner_candidates()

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
        if not self.env['res.partner'].has_access('create'):
            # R02: a marketing user who may not create Contacts keeps Odoo's own New (a mailing contact)
            return {'type': 'ir.actions.act_window', 'res_model': 'mailing.contact', 'view_mode': 'form',
                    'views': [(False, 'form')], 'target': 'current', 'name': self.env._('New'),
                    'context': {'default_list_ids': [list_id]} if list_id else {}}
        ctx = {'default_nc_mailing_list_ids': [list_id]} if list_id else {}
        return {'type': 'ir.actions.act_window', 'res_model': 'res.partner', 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'current', 'context': ctx,
                'name': self.env._('New Contact')}

    # ------------------------------------------------------------------ Email Marketing R03 (after e3c808bb)
    # Opening an EXISTING mailing contact used to show only Odoo's thin mailing-contact form, although 4,462 of
    # Fresh Origin's 4,463 rows are linked to a Contact. The row now opens the CONTACT's complete form (every
    # standard, custom and module field, with its stored values, read and written as the user - one record, so a
    # change is the same in Contacts and in Email Marketing). The mailing contact itself (subscriptions, opt-out,
    # blacklist, bounces, campaign history, Last Activity, its chatter) is untouched and one click away.
    def _nc_partner_candidates(self):
        self.ensure_one()
        email = self.email_normalized
        if not email:
            return self.env['res.partner']
        return self.env['res.partner'].search([('email_normalized', '=', email)], limit=3)

    def action_nc_open_contact(self):
        """Where a click on this mailing contact goes: its Contact's full form; a new, pre-filled (unsaved) Contact
        form when no Contact has its e-mail; the only Contact with its e-mail, shown without being linked; the
        mailing-contact form when the Contact cannot be chosen safely (several Contacts share the e-mail, or the
        linked one is not readable by this user)."""
        self.ensure_one()
        self.check_access('read')
        mailing_form = {'type': 'ir.actions.act_window', 'res_model': 'mailing.contact', 'res_id': self.id,
                        'views': [(False, 'form')], 'target': 'current'}
        partner = self.partner_id
        if partner:
            if not partner.has_access('read'):
                return mailing_form
            return self._nc_contact_form_action(partner)
        candidates = self._nc_partner_candidates()
        if len(candidates) == 1:
            return self._nc_contact_form_action(candidates)       # shown; linked only by an explicit choice
        if candidates or not self.email_normalized or not self.has_access('write') \
                or not self.env['res.partner'].has_access('create'):
            return mailing_form                                   # several Contacts share the e-mail / no e-mail
        ctx = {
            'default_name': self.name or self.email, 'default_email': self.email,
            'default_company_name': self.company_name or False,
            'default_country_id': self.country_id.id or False,
            'nc_link_mailing_contact_id': self.id,
            'nc_from_mailing_contact_id': self.id,
        }
        if 'nc_whatsapp' in self._fields and self.nc_whatsapp:
            ctx['default_nc_whatsapp'] = self.nc_whatsapp
        if 'nc_owner_id' in self._fields and self.nc_owner_id:
            ctx['default_user_id'] = self.nc_owner_id.id
        lists = self.subscription_ids.filtered(lambda s: not s.opt_out).list_id
        if lists:
            ctx['default_nc_mailing_list_ids'] = lists.ids
        return dict(self._nc_contact_form_action(self.env['res.partner']), context=ctx,
                    name=self.env._('Contact'))

    def _nc_contact_form_action(self, partner):
        """The very form of the Contacts application (contacts.action_contacts)."""
        return {'type': 'ir.actions.act_window', 'res_model': 'res.partner', 'res_id': partner.id,
                'views': [(self.env.ref('base.view_partner_form').id, 'form')], 'target': 'current',
                'context': {'nc_from_mailing_contact_id': self.id}}

    def action_nc_import_full_contacts(self):
        list_id = self._nc_current_list_id()
        if not self.env['res.partner'].has_access('create'):
            # R02: likewise Odoo's own mailing-contact import for a user who may not create Contacts
            return {'type': 'ir.actions.client', 'tag': 'import',
                    'params': {'model': 'mailing.contact',
                               'context': {'default_list_ids': [list_id]} if list_id else {}}}
        ctx = {'nc_default_mailing_list_id': list_id} if list_id else {}
        return {'type': 'ir.actions.client', 'tag': 'import',
                'params': {'model': 'res.partner', 'context': ctx}}
