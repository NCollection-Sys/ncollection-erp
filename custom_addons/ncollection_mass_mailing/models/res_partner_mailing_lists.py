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
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..wizards.audience import _contact_for, _stats

_logger = logging.getLogger(__name__)

SEPARATOR = '|'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    nc_mailing_list_ids = fields.Many2many(
        'mailing.list', string='Mailing List Memberships', compute='_compute_nc_mailing_list_ids',
        inverse='_inverse_nc_mailing_list_ids', search='_search_nc_mailing_list_ids',
        groups='mass_mailing.group_mass_mailing_user',
        help="The mailing lists this contact receives campaigns from.")
    nc_mailing_lists_import = fields.Char(
        string='Mailing Lists', compute='_compute_nc_mailing_lists_import', inverse='_inverse_nc_mailing_lists_import',
        groups='mass_mailing.group_mass_mailing_user',
        help="Import column: mailing list names separated by | (for example: UAE Buyers | European Buyers). Adds the "
             "contact to those existing lists; never removes a membership and never creates a list.")

    def _nc_mailing_contacts(self):
        return self.env['mailing.contact'].search([('partner_id', 'in', self.ids)]) if self.ids else \
            self.env['mailing.contact']

    @api.depends_context('uid')
    def _compute_nc_mailing_list_ids(self):
        if not self.env['mailing.subscription'].has_access('read'):
            self.nc_mailing_list_ids = False                # no Email Marketing right: nothing shown, no error
            return
        subs = self.env['mailing.subscription'].search([
            ('contact_id.partner_id', 'in', self.ids), ('opt_out', '=', False)]) if self.ids else []
        by_partner = {}
        for sub in subs:
            by_partner.setdefault(sub.contact_id.partner_id.id, self.env['mailing.list'])
            by_partner[sub.contact_id.partner_id.id] |= sub.list_id
        for partner in self:
            partner.nc_mailing_list_ids = by_partner.get(partner.id, self.env['mailing.list'])

    def _search_nc_mailing_list_ids(self, operator, value):
        self.env['mailing.subscription'].check_access('read')
        subs = self.env['mailing.subscription'].search([('list_id', operator, value), ('opt_out', '=', False)])
        return [('id', 'in', subs.contact_id.partner_id.ids)]

    def _compute_nc_mailing_lists_import(self):
        for partner in self:
            partner.nc_mailing_lists_import = (' %s ' % SEPARATOR).join(partner.nc_mailing_list_ids.mapped('name'))

    # ------------------------------------------------------------------ applying memberships
    def _nc_refused_emails(self, mlist, cache=None):
        """E-mails that must never be (re)subscribed to this list: opted out of it, or refused marketing.
        Computed once per list per operation (``cache``), not per row."""
        if cache is not None and mlist.id in cache:
            return cache[mlist.id]
        Subscription = self.env['mailing.subscription'].sudo()
        refused = set(Subscription.search([('list_id', '=', mlist.id), ('opt_out', '=', True)])
                      .contact_id.mapped('email_normalized'))
        if cache is not None and 'refused_all' in cache:
            refused |= cache['refused_all']
        else:
            everywhere = set(self.env['mailing.contact'].sudo().with_context(active_test=False).search(
                [('nc_marketing_refused', '=', True), ('email_normalized', '!=', False)]).mapped('email_normalized'))
            if cache is not None:
                cache['refused_all'] = everywhere
            refused |= everywhere
        if cache is not None:
            cache[mlist.id] = refused
        return refused

    def _nc_add_to_lists(self, lists, cache=None):
        Subscription = self.env['mailing.subscription']
        cache = {} if cache is None else cache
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
                if contact.email_normalized in self._nc_refused_emails(mlist, cache):
                    raise UserError(self.env._(
                        "%(email)s unsubscribed from %(list)s (or refused marketing e-mail): it is not added back.",
                        email=contact.email_normalized, list=mlist.name))
                Subscription.create({'contact_id': contact.id, 'list_id': mlist.id})
        # not stored, no @api.depends (it reads another model): drop the cached value so this transaction sees it
        self.invalidate_recordset(['nc_mailing_list_ids', 'nc_mailing_lists_import'])

    def _inverse_nc_mailing_list_ids(self):
        if not self.env['mailing.subscription'].has_access('read'):
            if any(partner.nc_mailing_list_ids for partner in self):
                self.env['mailing.subscription'].check_access('create')    # raises: no Email Marketing right
            return                                                       # nothing asked: nothing to do
        for partner in self:
            wanted = partner.nc_mailing_list_ids
            contacts = partner._nc_mailing_contacts()
            subs = self.env['mailing.subscription'].search([('contact_id', 'in', contacts.ids)]) if contacts else []
            active = self.env['mailing.list'].browse([s.list_id.id for s in subs if not s.opt_out])
            partner._nc_add_to_lists(wanted - active)
            for sub in subs:
                if sub.list_id not in wanted and not sub.opt_out:
                    sub.unlink()                        # a membership taken away here, not an opt-out
            partner.invalidate_recordset(['nc_mailing_list_ids', 'nc_mailing_lists_import'])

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
        if self.env.context.get('import_file'):   # Odoo's import (base_import sets it); runs as the user
            return self._nc_import_create_or_update(vals_list, default_list)
        partners = super().create(vals_list)
        wanted = self.env.context.get('nc_link_mailing_contact_id')
        if wanted and len(partners) == 1:
            # R03: the Contact made from an unlinked mailing contact's form owns that row (a no-op when the
            # Mailing Lists field already linked it through _contact_for)
            _contact_for(self.env, partners, _stats())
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
    def _nc_protected_partner_ids(self, partners):
        """Partners an import file never rewrites: a user's own (active or archived), a company's, a platform proxy."""
        partners = partners.sudo().with_context(active_test=False)
        protected = set(partners.filtered('user_ids').ids)
        protected |= set(self.env['res.company'].sudo().with_context(active_test=False).search(
            [('partner_id', 'in', partners.ids)]).partner_id.ids)
        if 'nc_platform_proxy' in partners._fields:
            protected |= set(partners.filtered('nc_platform_proxy').ids)
        return protected

    @api.model
    def _nc_import_create_or_update(self, vals_list, default_list=None):
        """Odoo's import, one canonical contact per e-mail (deterministic):
        * ONE search for every e-mail of the batch (not one per row), as the user (record rules apply);
        * exactly one visible, unprotected contact with that e-mail -> UPDATED with the row's NON-EMPTY values only
          (a blank cell never wipes what is stored);
        * several matches -> a new record, as Odoo does (nothing guessed);
        * the same new e-mail twice in one file -> created ONCE by its first row, later rows fill / override its
          non-empty values in file order;
        * no e-mail -> created as Odoo does.
        Odoo's import runs it in a savepoint per batch, so a refused row rolls back with its batch."""
        from odoo.tools import email_normalize  # noqa: PLC0415
        emails = [email_normalize(vals.get('email') or '') or False for vals in vals_list]
        wanted = sorted({e for e in emails if e})
        found = self.search([('email_normalized', 'in', wanted), ('type', '=', 'contact')]) \
            if wanted else self.browse()
        protected = self._nc_protected_partner_ids(found)
        by_email = {}
        for partner in found:
            by_email.setdefault(partner.email_normalized, self.browse())
            by_email[partner.email_normalized] |= partner
        Plain = super(ResPartnerImportMatch, self.with_context(import_file=False))
        plan = []                        # per row: ('existing', record) | ('new', index into to_create) | ('again', i)
        to_create, first_new = [], {}
        for vals, email in zip(vals_list, emails):
            match = by_email.get(email, self.browse()) if email else self.browse()
            if len(match) == 1 and match.id not in protected:
                plan.append(('existing', match, vals))
            elif email and len(match) != 1 and email in first_new:
                plan.append(('again', first_new[email], vals))
            else:
                if email and len(match) != 1:
                    first_new[email] = len(to_create)
                plan.append(('new', len(to_create), vals))
                to_create.append(vals)
        created = Plain.create(to_create) if to_create else self.browse()
        out = self.browse()
        for kind, ref, vals in plan:
            record = ref if kind == 'existing' else created[ref]
            if kind in ('existing', 'again'):
                update = {k: v for k, v in vals.items() if v not in (False, None, '', [])}
                if update:
                    _logger.info('contact import: partner %s updated from a row with the same e-mail', record.id)
                    record.write(update)
            out += record                                    # one record per row, order kept
        if default_list:
            mlist = self.env['mailing.list'].browse(int(default_list)).exists()
            cache = {}
            for partner in out:
                if mlist and partner.email and mlist not in partner.nc_mailing_list_ids:
                    partner._nc_add_to_lists(mlist, cache)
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
