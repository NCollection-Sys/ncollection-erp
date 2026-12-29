# -*- coding: utf-8 -*-
"""One contact, whichever application it is opened from (owner, 2026-12-29).

A mailing contact stays Odoo's own record (subscriptions, opt-outs, traces hang on it), but a person never sees two
forms, two histories or two sets of details for one contact:
  * every way of opening a mailing contact opens its Contact, in the Contacts form (``nc_open_contact`` for a list or
    a card, ``get_formview_action`` for links); only a mailing contact without a usable Contact keeps its own form;
  * the Contact's history also shows what was written on its mailing contact (e-mails, notes, campaign events);
  * name, e-mail, company, country and tags are edited in one place and followed by the other record.

Consent is never widened by this: a refusal keeps its address (the refusal is matched by it), and a new address that
had unsubscribed from a list is unsubscribed from it here too. A Contact that belongs to a user, a company or the
platform is never rewritten from Email Marketing.
"""
from odoo import api, models

SYNC_FLAG = 'nc_identity_sync'
PARTNER_TRIGGERS = {'name', 'email', 'country_id', 'category_id', 'company_name', 'parent_id', 'is_company'}
MAILING_TO_PARTNER = {'name': 'name', 'email': 'email', 'country_id': 'country_id', 'tag_ids': 'category_id',
                      'company_name': 'company_name'}


class ResPartnerUnified(models.Model):
    _inherit = 'res.partner'

    def _nc_mailing_identity(self):
        """What a mailing contact shows of its Contact, in the mailing contact's own fields."""
        self.ensure_one()
        return {'name': self.name or False, 'email': self.email or False, 'country_id': self.country_id.id,
                'company_name': self.commercial_company_name or False, 'tag_ids': sorted(self.category_id.ids)}

    def write(self, vals):
        if self.env.context.get(SYNC_FLAG) or not PARTNER_TRIGGERS & set(vals):
            return super().write(vals)
        partners = self.sudo() | self.sudo().child_ids            # people carry the name of their company
        contacts = self.env['mailing.contact'].sudo().search([('partner_id', 'in', partners.ids)])
        if not contacts:
            return super().write(vals)
        before = {p.id: p._nc_mailing_identity() for p in contacts.partner_id}
        result = super().write(vals)
        after = {p.id: p._nc_mailing_identity() for p in contacts.partner_id}
        for contact in contacts:
            old, new = before[contact.partner_id.id], after[contact.partner_id.id]
            contact._nc_follow_contact({k: v for k, v in new.items() if v != old[k]}, old)
        return result

    def message_post(self, **kwargs):
        message = super().message_post(**kwargs)
        if self:
            self.env['mailing.contact'].sudo().search(
                [('partner_id', 'in', self.ids)])._nc_recompute_last_activity()
        return message


class MailingContactUnified(models.Model):
    _inherit = 'mailing.contact'

    # ------------------------------------------------------------------ one form
    @api.model
    def nc_open_contact(self, contact_id, shown_ids=()):
        """Where a click on a mailing contact goes, and the Contacts of the other rows shown, for the form's
        previous / next arrows."""
        contact = self.browse(int(contact_id)).exists()
        contact.check_access('read')
        action = contact.action_nc_open_contact() if contact else False
        if not action or action['res_model'] != 'res.partner':
            return {'action': False, 'res_ids': []}
        partners = self.browse([int(i) for i in shown_ids]).exists().partner_id._filtered_access('read')
        res_ids = partners.ids if action.get('res_id') in partners.ids else []
        return {'action': action, 'res_ids': res_ids}

    def get_formview_action(self, access_uid=None):
        self.ensure_one()
        partner = self.partner_id
        if partner and not self.env.context.get('nc_stay_on_mailing_contact') \
                and partner.with_user(access_uid or self.env.uid).has_access('read'):
            return partner.get_formview_action(access_uid=access_uid)
        return super().get_formview_action(access_uid=access_uid)

    # ------------------------------------------------------------------ one set of details
    def _nc_follow_contact(self, changes, old):
        """The Contact changed: this mailing contact shows the same. One of several mailing contacts of a Contact
        follows only what it had in common with it."""
        self.ensure_one()
        if self.search_count([('partner_id', '=', self.partner_id.id)], limit=2) > 1:
            mine = {'name': self.name or False, 'email': self.email or False, 'country_id': self.country_id.id,
                    'company_name': self.company_name or False, 'tag_ids': sorted(self.tag_ids.ids)}
            changes = {k: v for k, v in changes.items() if mine[k] == old[k]}
        if self.nc_marketing_refused:
            changes.pop('email', None)                           # the refusal is matched by this address
        if not changes:
            return
        if 'tag_ids' in changes:
            changes['tag_ids'] = [(6, 0, changes['tag_ids'])]
        self.with_context(**{SYNC_FLAG: True, 'tracking_disable': True}).write(changes)
        if changes.get('email'):
            for sub in self.subscription_ids.filtered(lambda s: not s.opt_out):
                if self.email_normalized in self.partner_id._nc_refused_emails(sub.list_id):
                    sub.opt_out = True

    def write(self, vals):
        result = super().write(vals)
        fields_ = set(MAILING_TO_PARTNER) & set(vals)
        # as the user only: a public page (sudo) never writes on a Contact
        if fields_ and not self.env.context.get(SYNC_FLAG) and not self.env.su and 'partner_id' not in vals:
            self._nc_update_contact(fields_)
        return result

    def _nc_update_contact(self, names):
        partners = self.partner_id._filtered_access('write')
        protected = self.env['res.partner']._nc_protected_partner_ids(partners) if partners else set()
        for contact in self:
            partner = contact.partner_id
            if partner not in partners or partner.id in protected or \
                    self.sudo().search_count([('partner_id', '=', partner.id)], limit=2) > 1:
                continue
            identity, changes = partner._nc_mailing_identity(), {}
            for name in names:
                value = contact[name]
                value = (value.id if name == 'country_id' else sorted(value.ids) if name == 'tag_ids'
                         else value or False)
                if value == identity[name] or name == 'name' and not value:
                    continue
                if name == 'company_name' and (partner.is_company or partner.parent_id):
                    continue                                     # that name belongs to another Contact
                changes[MAILING_TO_PARTNER[name]] = [(6, 0, value)] if name == 'tag_ids' else value
            if changes:
                partner.with_context(**{SYNC_FLAG: True}).write(changes)


class MailMessageUnified(models.Model):
    _inherit = 'mail.message'

    @api.model
    def _message_fetch(self, domain, *, thread=None, before=None, after=None, around=None, limit=30, **kwargs):
        """The history of a Contact includes what was written on its mailing contact. Each history is read by Odoo's
        own method (as the user), then merged in its order."""
        def fetch(record):
            return super(MailMessageUnified, self)._message_fetch(
                domain, thread=record, before=before, after=after, around=around, limit=limit, **kwargs)

        res = fetch(thread)
        if not thread or thread._name != 'res.partner' or self.env.su \
                or not self.env['mailing.contact'].has_access('read'):
            return res
        contacts = self.env['mailing.contact'].search([('partner_id', '=', thread.id)])
        if not contacts:
            return res
        parts = [res] + [fetch(contact) for contact in contacts]
        if 'count' in res:
            res['count'] = sum(part['count'] for part in parts)
        messages = self.browse(sorted({i for part in parts for i in part['messages'].ids}, reverse=True))
        if around is not None:
            older = messages.filtered(lambda m: m.id <= around)[:limit // 2]
            newer = messages.filtered(lambda m: m.id > around)
            messages = newer[max(len(newer) - limit // 2, 0):] + older
        elif after:
            messages = messages[max(len(messages) - limit, 0):]
        else:
            messages = messages[:limit]
        res['messages'] = messages
        return res
