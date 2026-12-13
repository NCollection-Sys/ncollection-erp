# -*- coding: utf-8 -*-
"""Directive five, R10 / R11: Mailing List membership as part of the CONTACT itself (one canonical record).

The contact (``res.partner``) stays the business record; its mailing contact (``mailing.contact``, Odoo's own, linked
by ``partner_id``) carries the subscriptions, created or linked with the same rule as "Import from Contacts"
(wizards/audience.py ``_contact_for``: linked > same email unlinked > new; never a duplicate).

* ``nc_mailing_list_ids``  - the searchable multi-select on the contact form: add / remove memberships. Adding a list
  the e-mail opted out of, or refused marketing, is REFUSED with the list named (never silently re-subscribed);
  removing a list removes the membership (it is not an opt-out).
* ``nc_mailing_lists_import`` - the "Mailing Lists" import column: list NAMES separated by ``|``. Additive only (a
  blank cell or an omitted list never removes a membership); every name must match exactly one list the user can
  read, else the row is refused with the name (Odoo's import reports the row); a list is never created by an import.
Respects record rules (lists are read as the user) and one tenant = one database.
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

from ..wizards.audience import _contact_for, _stats

SEPARATOR = '|'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    nc_mailing_list_ids = fields.Many2many(
        'mailing.list', string='Mailing List Memberships', compute='_compute_nc_mailing_list_ids',
        inverse='_inverse_nc_mailing_list_ids', search='_search_nc_mailing_list_ids',
        help="The mailing lists this contact receives campaigns from.")
    nc_mailing_lists_import = fields.Char(
        string='Mailing Lists', compute='_compute_nc_mailing_lists_import', inverse='_inverse_nc_mailing_lists_import',
        help="Import column: mailing list names separated by | (for example: UAE Buyers | European Buyers). Adds the "
             "contact to those existing lists; never removes a membership and never creates a list.")

    def _nc_mailing_contacts(self):
        return self.env['mailing.contact'].search([('partner_id', 'in', self.ids)]) if self.ids else \
            self.env['mailing.contact']

    @api.depends_context('uid')
    def _compute_nc_mailing_list_ids(self):
        subs = self.env['mailing.subscription'].search([
            ('contact_id.partner_id', 'in', self.ids), ('opt_out', '=', False)]) if self.ids else []
        by_partner = {}
        for sub in subs:
            by_partner.setdefault(sub.contact_id.partner_id.id, self.env['mailing.list'])
            by_partner[sub.contact_id.partner_id.id] |= sub.list_id
        for partner in self:
            partner.nc_mailing_list_ids = by_partner.get(partner.id, self.env['mailing.list'])

    def _search_nc_mailing_list_ids(self, operator, value):
        subs = self.env['mailing.subscription'].search([('list_id', operator, value), ('opt_out', '=', False)])
        return [('id', 'in', subs.contact_id.partner_id.ids)]

    def _compute_nc_mailing_lists_import(self):
        for partner in self:
            partner.nc_mailing_lists_import = (' %s ' % SEPARATOR).join(partner.nc_mailing_list_ids.mapped('name'))

    # ------------------------------------------------------------------ applying memberships
    def _nc_refused_emails(self, mlist):
        Subscription = self.env['mailing.subscription'].sudo()
        refused = set(Subscription.search([('list_id', '=', mlist.id), ('opt_out', '=', True)])
                      .contact_id.mapped('email_normalized'))
        refused |= set(self.env['mailing.contact'].sudo().with_context(active_test=False).search(
            [('nc_marketing_refused', '=', True), ('email_normalized', '!=', False)]).mapped('email_normalized'))
        return refused

    def _nc_add_to_lists(self, lists):
        Subscription = self.env['mailing.subscription']
        for partner in self:
            if not lists:
                continue
            contact = _contact_for(self.env, partner, _stats())
            if not contact:
                raise UserError(self.env._("%s needs a valid e-mail address to join a mailing list.",
                                           partner.display_name))
            current = Subscription.search([('contact_id', '=', contact.id), ('list_id', 'in', lists.ids)])
            opted_out = current.filtered('opt_out').list_id
            if opted_out:
                raise UserError(self.env._(
                    "%(email)s unsubscribed from %(list)s: it is not added back.",
                    email=contact.email_normalized, list=', '.join(opted_out.mapped('name'))))
            for mlist in lists - current.list_id:
                if contact.email_normalized in self._nc_refused_emails(mlist):
                    raise UserError(self.env._(
                        "%(email)s unsubscribed from %(list)s (or refused marketing e-mail): it is not added back.",
                        email=contact.email_normalized, list=mlist.name))
                Subscription.create({'contact_id': contact.id, 'list_id': mlist.id})

    def _inverse_nc_mailing_list_ids(self):
        for partner in self:
            wanted = partner.nc_mailing_list_ids
            contacts = partner._nc_mailing_contacts()
            subs = self.env['mailing.subscription'].search([('contact_id', 'in', contacts.ids)]) if contacts else []
            active = self.env['mailing.list'].browse([s.list_id.id for s in subs if not s.opt_out])
            partner._nc_add_to_lists(wanted - active)
            for sub in subs:
                if sub.list_id not in wanted and not sub.opt_out:
                    sub.unlink()                        # a membership taken away here, not an opt-out

    @api.model
    def _nc_resolve_lists(self, text):
        names = [part.strip() for part in (text or '').split(SEPARATOR) if part.strip()]
        lists = self.env['mailing.list']
        for name in names:
            found = self.env['mailing.list'].search([('name', '=ilike', name)], limit=2)
            if not found:
                raise UserError(self.env._('The mailing list "%s" does not exist (create it first).', name))
            if len(found) > 1:
                raise UserError(self.env._('Several mailing lists are called "%s": rename one of them.', name))
            lists |= found
        return lists

    def _inverse_nc_mailing_lists_import(self):
        for partner in self:
            text = partner.nc_mailing_lists_import
            if not text or text == partner._origin_lists_text():
                continue                                          # blank / unchanged: nothing removed, nothing added
            partner._nc_add_to_lists(self._nc_resolve_lists(text))

    def _origin_lists_text(self):
        return (' %s ' % SEPARATOR).join(self.sudo().nc_mailing_list_ids.mapped('name'))

    # ------------------------------------------------------------------ created from inside a mailing list
    @api.model_create_multi
    def create(self, vals_list):
        default_list = self.env.context.get('nc_default_mailing_list_id')
        if self.env.context.get('import_file'):
            return self._nc_import_create_or_update(vals_list, default_list)
        partners = super().create(vals_list)
        if default_list:
            mlist = self.env['mailing.list'].browse(int(default_list)).exists()
            for partner, vals in zip(partners, vals_list):
                if mlist and partner.email and 'nc_mailing_list_ids' not in vals and \
                        mlist not in partner.nc_mailing_list_ids:
                    partner._nc_add_to_lists(mlist)
        return partners


class ResPartnerImportMatch(models.Model):
    """Directive five, R10 / R11: an IMPORT updates the existing contact with the same e-mail address instead of
    creating a second one (Odoo's own import creates a new record for every row without an ID). Exactly one existing
    contact with that normalised address -> updated; none -> created; several -> created as Odoo does (ambiguous, so
    nothing is guessed). A row with an explicit ID is Odoo's own update and never reaches here."""
    _inherit = 'res.partner'

    @api.model
    def _nc_import_create_or_update(self, vals_list, default_list=None):
        from odoo.tools import email_normalize  # noqa: PLC0415 - local, the module imports it lazily
        out = self.browse()
        to_create = []
        order = []
        for vals in vals_list:
            email = email_normalize(vals.get('email') or '')
            match = self.search([('email_normalized', '=', email)], limit=2) if email else self.browse()
            if len(match) == 1:
                match.write(vals)
                order.append(match)
            else:
                to_create.append(vals)
                order.append(None)
        created = iter(super(ResPartnerImportMatch, self.with_context(import_file=False)).create(to_create)
                       if to_create else [])
        for item in order:
            out += item if item is not None else next(created)   # one record per row, order kept
        if default_list:
            mlist = self.env['mailing.list'].browse(int(default_list)).exists()
            for partner in out:
                if mlist and partner.email and mlist not in partner.nc_mailing_list_ids:
                    partner._nc_add_to_lists(mlist)
        return out


class ResPartnerImportTemplate(models.Model):
    _inherit = 'res.partner'

    @api.model
    def get_import_templates(self):
        # Contacts' own workbook stays first; the same workbook plus the "Mailing Lists" column (names separated
        # by |) is offered next to it, in Contacts and in Email Marketing alike
        return super().get_import_templates() + [{
            'label': self.env._('Import Template for Contacts with Mailing Lists'),
            'template': '/ncollection_mass_mailing/static/xls/contacts_import_template.xlsx',
        }]
