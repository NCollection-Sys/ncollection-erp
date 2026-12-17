# -*- coding: utf-8 -*-
"""Two small wizards, both running as the user (their own access to contacts and mailings decides):

* ``ncollection.mailing.audience`` - Add Existing Contacts / Exclude Contacts on a mailing. Contacts come from any
  mailing list, or straight from Contacts (a contact not yet a mailing contact gets a mailing contact of its own,
  linked, on NO list: including it changes no list).
* ``ncollection.mailing.import.partner`` - Import from Contacts into a mailing list: link, never duplicate, never
  change consent; a report of what happened.
"""
from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import email_normalize


def _contact_for(env, partner, stats):
    """The mailing contact of this contact: the linked one, else an unlinked one with the same email (linked now),
    else a new one (source: Contacts). None without a usable email."""
    email = email_normalize(partner.email or '')
    if not email:
        stats['no_email'] += 1
        return None
    Contact = env['mailing.contact']
    contact = Contact.search([('partner_id', '=', partner.id)], order='id', limit=1)
    if contact:
        return contact
    # Email Marketing R03: a Contact saved from an existing mailing contact's pre-filled form takes THAT row (the
    # one the user opened), never another unlinked row that happens to share the e-mail
    wanted = env.context.get('nc_link_mailing_contact_id')
    if wanted:
        contact = Contact.search([('id', '=', int(wanted)), ('partner_id', '=', False),
                                  ('email_normalized', '=', email)], limit=1)
        if contact:
            contact.partner_id = partner
            stats['linked'] += 1
            return contact
    contact = Contact.search([('partner_id', '=', False), ('email_normalized', '=', email)], order='id', limit=1)
    if contact:
        contact.partner_id = partner          # linked; its own name, email and subscriptions are left as they are
        stats['linked'] += 1
        return contact
    stats['created'] += 1
    return Contact.with_context(nc_mailing_source='contacts').create({
        'name': partner.name, 'email': partner.email, 'partner_id': partner.id,
        'company_name': partner.commercial_company_name or False,
        'country_id': partner.country_id.id, 'tag_ids': [Command.set(partner.category_id.ids)]})


def _stats():
    return dict(no_email=0, linked=0, created=0, already=0, added=0, refused=0)


class NcMailingAudience(models.TransientModel):
    _name = 'ncollection.mailing.audience'
    _description = 'Mailing Audience: Include / Exclude Contacts'

    mailing_id = fields.Many2one('mailing.mailing', required=True, ondelete='cascade')
    mode = fields.Selection([('include', 'Add Existing Contacts'), ('exclude', 'Exclude Contacts')], required=True,
                            default='include')
    list_ids = fields.Many2many(related='mailing_id.contact_list_ids', string='Selected Lists')
    contact_ids = fields.Many2many('mailing.contact', string='Mailing Contacts')
    partner_ids = fields.Many2many('res.partner', string='From Contacts', domain=[('email', '!=', False)])
    consent_confirmed = fields.Boolean(
        string='These people agreed to receive marketing email',
        help="People picked from Contacts are on no mailing list, so no list records their consent: confirm it.")

    def action_apply(self):
        self.ensure_one()
        mailing = self.mailing_id
        if mailing.state in ('sending', 'done'):
            raise UserError(self.env._("The audience of a mailing that is sending or sent cannot change."))
        if self.mode == 'include' and self.partner_ids and not self.consent_confirmed:
            raise UserError(self.env._(
                "Confirm that the people picked from Contacts agreed to receive marketing email."))
        contacts = self.contact_ids
        stats = _stats()
        for partner in self.partner_ids:
            contact = _contact_for(self.env, partner, stats)
            if contact:
                contacts |= contact
        if self.mode == 'include':
            # an exclusion still wins over an inclusion (the rule in mailing_mailing.py); remove it to send
            mailing.write({'nc_include_contact_ids': [Command.link(c.id) for c in contacts]})
        else:
            mailing.write({'nc_exclude_contact_ids': [Command.link(c.id) for c in contacts]})
        return {'type': 'ir.actions.act_window_close'}


class NcMailingImportPartner(models.TransientModel):
    _name = 'ncollection.mailing.import.partner'
    _description = 'Import from Contacts'

    list_id = fields.Many2one('mailing.list', string='Mailing List', required=True, ondelete='cascade')
    partner_ids = fields.Many2many('res.partner', string='Contacts', domain=[('email', '!=', False)])
    # people whose mailing contact is already on the list (the picker offers only the others)
    in_list_partner_ids = fields.Many2many('res.partner', compute='_compute_in_list_partner_ids')
    state = fields.Selection([('select', 'Select'), ('done', 'Done')], default='select')
    result_created = fields.Integer('New Mailing Contacts', readonly=True)
    result_linked = fields.Integer('Linked to Existing Mailing Contacts', readonly=True)
    result_added = fields.Integer('Added to the List', readonly=True)
    result_already = fields.Integer('Already in the List', readonly=True)
    result_no_email = fields.Integer('Skipped: no Email', readonly=True)
    result_refused = fields.Integer('Skipped: Unsubscribed', readonly=True,
                                    help="The email opted out of this list, or refused marketing: not re-subscribed.")
    consent_confirmed = fields.Boolean(
        string='These people agreed to receive marketing email',
        help="Adding people to a mailing list subscribes them: confirm they agreed to receive marketing email.")

    @api.depends('list_id')
    def _compute_in_list_partner_ids(self):
        for wizard in self:
            wizard.in_list_partner_ids = self.env['mailing.contact'].search([
                ('list_ids', 'in', wizard.list_id.ids), ('partner_id', '!=', False)]).partner_id

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if not res.get('list_id') and self.env.context.get('active_model') == 'mailing.list':
            res['list_id'] = self.env.context.get('active_id')
        return res

    def action_import(self):
        self.ensure_one()
        if self.partner_ids and not self.consent_confirmed:
            raise UserError(self.env._(
                "Confirm that the people picked from Contacts agreed to receive marketing email."))
        stats = _stats()
        target = self.list_id
        Subscription = self.env['mailing.subscription']
        member = set(Subscription.search([('list_id', '=', target.id)]).contact_id.ids)   # read from the database
        # consent is per EMAIL in Odoo (mailing.list._mailing_get_opt_out_list): an email that opted out of this list
        # on any of its rows, or refused marketing, is never added back by an import
        refused = set(Subscription.search([('list_id', '=', target.id), ('opt_out', '=', True)])
                      .contact_id.mapped('email_normalized'))
        refused |= set(self.env['mailing.contact'].with_context(active_test=False).search(
            [('nc_marketing_refused', '=', True)]).mapped('email_normalized'))
        for partner in self.partner_ids:
            contact = _contact_for(self.env, partner, stats)
            if not contact:
                continue
            if contact.id in member:
                stats['already'] += 1
                continue
            if contact.email_normalized in refused:
                stats['refused'] += 1
                continue
            # a NEW membership only; an existing subscription (and its opt-out) is never touched
            Subscription.create({'contact_id': contact.id, 'list_id': target.id})
            member.add(contact.id)
            stats['added'] += 1
        self.write({'state': 'done', 'result_created': stats['created'], 'result_linked': stats['linked'],
                    'result_added': stats['added'], 'result_already': stats['already'],
                    'result_no_email': stats['no_email'], 'result_refused': stats['refused']})
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id, 'view_mode': 'form',
                'target': 'new', 'name': self.env._("Import from Contacts")}


class NcMailingAudienceCount(models.TransientModel):
    _name = 'ncollection.mailing.audience.count'
    _description = 'Mailing Audience Count'

    mailing_id = fields.Many2one('mailing.mailing', required=True, ondelete='cascade')
    from_lists = fields.Integer(readonly=True)
    added = fields.Integer(readonly=True)
    excluded = fields.Integer(readonly=True)
    duplicates = fields.Integer('Duplicates Removed', readonly=True)
    suppressed = fields.Integer(readonly=True,
                                help="Blacklisted, opted out, refused, or without a valid email address.")
    already = fields.Integer('Already Sent', readonly=True)
    final = fields.Integer(string='Final Recipients', readonly=True)
    sample = fields.Integer('A/B Test Sample', readonly=True,
                            help="This A/B test mailing goes to a random sample of this size.")

    def action_preview(self):
        return self.mailing_id.action_nc_preview_audience()
