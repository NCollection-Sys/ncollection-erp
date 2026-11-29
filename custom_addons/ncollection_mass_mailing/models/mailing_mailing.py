# -*- coding: utf-8 -*-
"""Campaign-level audience: Mailing Lists, plus contacts included for THIS mailing, minus contacts excluded from it.

One rule, used by the count, the preview, the test of the send and the send itself (``_get_recipients_domain`` is
Odoo's own hook for "the recipients at the time of sending", and ``_compute_total`` counts with it):

    audience = (contacts of the selected lists  UNION  included contacts)  MINUS  excluded contacts

and then Odoo's own sending rules, unchanged: the blacklist, an invalid or missing email, the same email once only,
and the opt-outs (``_get_opt_out_list``), to which this adds two things so that nothing here can override consent:
  * an EXCLUDED contact's email is opted out of this mailing (exclusion wins, even if the same email reaches it
    through another contact row);
  * an INCLUDED contact that opted out of any list is opted out (an inclusion never re-subscribes anyone).
Nothing here changes a list, a subscription, an opt-out or the blacklist. Mailings that use no inclusion or
exclusion (every existing and queued mailing) resolve exactly as before.
"""
from odoo import api, fields, models
from odoo.fields import Domain


class MailingMailing(models.Model):
    _inherit = 'mailing.mailing'

    nc_include_contact_ids = fields.Many2many(
        'mailing.contact', 'nc_mailing_include_contact_rel', 'mailing_id', 'contact_id', string='Also Include',
        copy=True, help="Contacts added to THIS mailing only. Their list memberships do not change.")
    nc_exclude_contact_ids = fields.Many2many(
        'mailing.contact', 'nc_mailing_exclude_contact_rel', 'mailing_id', 'contact_id', string='Exclude',
        copy=True, help="Contacts left out of THIS mailing only. Nothing else about them changes.")
    nc_aud_lists = fields.Integer('From Lists', compute='_compute_nc_audience')
    nc_aud_added = fields.Integer('Added', compute='_compute_nc_audience')
    nc_aud_excluded = fields.Integer('Excluded', compute='_compute_nc_audience')
    nc_aud_duplicates = fields.Integer('Duplicates Removed', compute='_compute_nc_audience')
    nc_aud_suppressed = fields.Integer('Suppressed', compute='_compute_nc_audience',
                                       help="Blacklisted, opted out, or without a valid email address.")
    nc_aud_final = fields.Integer('Final Recipients', compute='_compute_nc_audience')

    def _nc_on_lists(self):
        return self.mailing_model_real == 'mailing.contact' and self.mailing_model_name == 'mailing.list'

    # ------------------------------------------------------------------ the one rule
    def _get_recipients_domain(self):
        domain = super()._get_recipients_domain()
        if not self._nc_on_lists():
            return domain
        if self.nc_include_contact_ids:
            domain = domain | Domain('id', 'in', self.nc_include_contact_ids.ids)
        if self.nc_exclude_contact_ids:
            domain = domain & Domain('id', 'not in', self.nc_exclude_contact_ids.ids)
        return domain

    def _get_opt_out_list(self):
        opt_out = super()._get_opt_out_list()
        if not self._nc_on_lists() or not (self.nc_include_contact_ids or self.nc_exclude_contact_ids):
            return opt_out
        opt_out = set(opt_out or ())
        opt_out |= {email for email in self.nc_exclude_contact_ids.mapped('email_normalized') if email}
        on_lists = set(self.env['mailing.contact'].search([
            ('id', 'in', self.nc_include_contact_ids.ids), ('list_ids', 'in', self.contact_list_ids.ids)]).ids)
        added_only = self.nc_include_contact_ids.filtered(lambda contact: contact.id not in on_lists)
        opted_out = self.env['mailing.subscription'].search([
            ('contact_id', 'in', added_only.ids), ('opt_out', '=', True)]).contact_id
        opt_out |= {email for email in opted_out.mapped('email_normalized') if email}
        return opt_out

    # ------------------------------------------------------------------ preview (the same rule, counted)
    def _nc_audience(self):
        """The audience as the send will resolve it: counts and the final contact ids (email-unique)."""
        self.ensure_one()
        Contact = self.env['mailing.contact']
        result = dict(lists=0, added=0, excluded=0, duplicates=0, suppressed=0, final_ids=[])
        if not self._nc_on_lists():
            return result
        base = Domain(self._parse_mailing_domain())
        from_lists = set(Contact.search(base).ids)
        included = set(self.nc_include_contact_ids.ids)
        excluded = set(self.nc_exclude_contact_ids.ids)
        result['lists'] = len(from_lists)
        result['added'] = len(included - from_lists - excluded)
        result['excluded'] = len((from_lists | included) & excluded)
        candidates = Contact.search_read([('id', 'in', list((from_lists | included) - excluded))],
                                         ['email_normalized', 'is_blacklisted'], order='id')
        opt_out = self._get_opt_out_list() or set()
        seen = set()
        for row in candidates:
            email = row['email_normalized']
            if not email or row['is_blacklisted'] or email in opt_out:
                result['suppressed'] += 1
            elif email in seen:
                result['duplicates'] += 1
            else:
                seen.add(email)
                result['final_ids'].append(row['id'])
        return result

    @api.depends('contact_list_ids', 'nc_include_contact_ids', 'nc_exclude_contact_ids', 'mailing_domain',
                 'mailing_model_id')
    def _compute_nc_audience(self):
        for mailing in self:
            if not mailing.id or not mailing._nc_on_lists():
                counts = {}
            else:
                counts = mailing._nc_audience()
            mailing.nc_aud_lists = counts.get('lists', 0)
            mailing.nc_aud_added = counts.get('added', 0)
            mailing.nc_aud_excluded = counts.get('excluded', 0)
            mailing.nc_aud_duplicates = counts.get('duplicates', 0)
            mailing.nc_aud_suppressed = counts.get('suppressed', 0)
            mailing.nc_aud_final = len(counts.get('final_ids', []))

    def action_nc_preview_audience(self):
        self.ensure_one()
        final = self._nc_audience()['final_ids']
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Final Recipients"), 'res_model': 'mailing.contact',
            'view_mode': 'list,form', 'domain': [('id', 'in', final)], 'target': 'current',
            'context': {'create': False},
        }

    def action_nc_select_contacts(self):
        self.ensure_one()
        mode = self.env.context.get('nc_mode') if self.env.context.get('nc_mode') in ('include', 'exclude') \
            else 'include'
        return {
            'type': 'ir.actions.act_window', 'res_model': 'ncollection.mailing.audience', 'view_mode': 'form',
            'target': 'new',
            'name': self.env._("Add Existing Contacts") if mode == 'include' else self.env._("Exclude Contacts"),
            'context': {'default_mailing_id': self.id, 'default_mode': mode},
        }
