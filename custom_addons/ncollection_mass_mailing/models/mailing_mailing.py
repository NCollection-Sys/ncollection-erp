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
from odoo import fields, models, tools
from odoo.exceptions import UserError
from odoo.fields import Domain


class MailingMailing(models.Model):
    _inherit = 'mailing.mailing'

    nc_include_contact_ids = fields.Many2many(
        'mailing.contact', 'nc_mailing_include_contact_rel', 'mailing_id', 'contact_id', string='Also Include',
        copy=True, help="Contacts added to THIS mailing only. Their list memberships do not change.")
    nc_exclude_contact_ids = fields.Many2many(
        'mailing.contact', 'nc_mailing_exclude_contact_rel', 'mailing_id', 'contact_id', string='Exclude',
        copy=True, help="Contacts left out of THIS mailing only. Nothing else about them changes.")

    def _nc_on_lists(self):
        return self.mailing_model_real == 'mailing.contact' and self.mailing_model_name == 'mailing.list'

    def write(self, vals):
        if {'nc_include_contact_ids', 'nc_exclude_contact_ids'} & set(vals) and \
                any(mailing.state in ('sending', 'done') for mailing in self):
            raise UserError(self.env._("The audience of a mailing that is sending or sent cannot change."))
        return super().write(vals)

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

    def _nc_added_only(self):
        """Included contacts that this mailing does NOT reach through its own lists."""
        on_lists = set(self.env['mailing.contact'].search([
            ('id', 'in', self.nc_include_contact_ids.ids), ('list_ids', 'in', self.contact_list_ids.ids)]).ids)
        return self.nc_include_contact_ids.filtered(lambda contact: contact.id not in on_lists)

    def _get_opt_out_list(self):
        opt_out = super()._get_opt_out_list()
        refused = self._nc_refused_bypass_emails()
        if refused:
            opt_out = set(opt_out or ()) | refused
        if not self._nc_on_lists() or not (self.nc_include_contact_ids or self.nc_exclude_contact_ids):
            return opt_out
        opt_out = set(opt_out or ())
        opt_out |= {email for email in self.nc_exclude_contact_ids.mapped('email_normalized') if email}
        added_only = self._nc_added_only()
        emails = {email for email in added_only.mapped('email_normalized') if email}
        if emails:
            # an inclusion never overrides a refusal: an email that opted out of ANY list, or refused marketing
            # through the unsubscribe link of a mailing it was included in, is not sent to by inclusion
            opted_out = self.env['mailing.subscription'].search([
                ('contact_id.email_normalized', 'in', list(emails)), ('opt_out', '=', True)]).contact_id
            refused_rows = self.env['mailing.contact'].with_context(active_test=False).search([
                ('email_normalized', 'in', list(emails)), ('nc_marketing_refused', '=', True)])
            opt_out |= {email for email in (opted_out | refused_rows).mapped('email_normalized') if email}
        return opt_out

    def _nc_refused_bypass_emails(self):
        """Recorded refusals this mailing must not reach through ANOTHER path than inclusion:
          * a mailing on another model (Contacts, leads, ...): it has no lists of its own, so every refused email
            is left out;
          * a mailing on lists: a refused email whose subscription to one of these lists was made AFTER the refusal
            (someone added the person to a list later). Lists the person was already on before refusing keep
            Odoo's per-list unsubscribe; no other list is touched."""
        self.ensure_one()
        Contact = self.env['mailing.contact'].sudo().with_context(active_test=False)
        refused = Contact.search([('nc_marketing_refused', '=', True)])
        if not refused:
            return set()
        if not self._nc_on_lists():
            return {email for email in refused.mapped('email_normalized') if email}
        # earliest refusal per email: a NEW contact row with the same address is the same person
        refused_on = {}
        for contact in refused:
            # no date recorded: the row's creation, the EARLIEST possible moment (never a later edit: fail closed)
            email, when = contact.email_normalized, contact.nc_marketing_refused_date or contact.create_date
            if email and (email not in refused_on or when < refused_on[email]):
                refused_on[email] = when
        if not refused_on:
            return set()
        emails = set()
        subscriptions = self.env['mailing.subscription'].sudo().search([
            ('contact_id.email_normalized', 'in', list(refused_on)), ('list_id', 'in', self.contact_list_ids.ids)])
        for subscription in subscriptions:
            email = subscription.contact_id.email_normalized
            # no create_date yet = made in this very transaction, so after any recorded refusal
            if not subscription.create_date or subscription.create_date >= refused_on[email]:
                emails.add(email)
        return emails

    def _nc_record_refusal(self, email):
        """The unsubscribe link of THIS mailing was used. Odoo opts the email out of the mailing's lists; a person
        this mailing reached only by inclusion is on none of them, so their refusal is recorded on every mailing
        contact with that email: no later inclusion sends to it. No list is joined or left."""
        self.ensure_one()
        normalized = tools.email_normalize(email or '')
        if not normalized or not self._nc_on_lists() or not self.nc_include_contact_ids:
            return False
        if normalized not in set(self._nc_added_only().mapped('email_normalized')):
            return False
        contacts = self.env['mailing.contact'].with_context(active_test=False).search([
            ('email_normalized', '=', normalized), ('nc_marketing_refused', '=', False)])
        if contacts:
            contacts.write({'nc_marketing_refused': True, 'nc_marketing_refused_date': fields.Datetime.now()})
            for contact in contacts:
                contact.with_context(mail_post_autofollow_author_skip=True).message_post(
                    body=self.env._("Unsubscribed through the mailing %(mailing)s: no longer sent to by inclusion.",
                                    mailing=self.subject or self.id),
                    subtype_id=self.env['ir.model.data']._xmlid_to_res_id('mail.mt_note'))
        return True

    # ------------------------------------------------------------------ preview (the same rule, counted on request)
    def _nc_audience(self):
        """The audience as the send will resolve it: counts and the final contact ids (email-unique)."""
        self.ensure_one()
        Contact = self.env['mailing.contact']
        result = dict(lists=0, added=0, excluded=0, duplicates=0, suppressed=0, already=0, final_ids=[],
                      sample=False)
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
        # contacts already mailed, by Odoo's own rule (_get_remaining_recipients): this mailing's traces, or for an
        # A/B winner every sibling's (a resumed, partly sent or winner mailing never sends twice)
        done = set()
        if self.id:
            trace_domain = [('model', '=', self.mailing_model_real)]
            if self.ab_testing_enabled and self.ab_testing_is_winner_mailing:
                trace_domain.append(('mass_mailing_id', 'in', self._get_ab_testing_siblings_mailings().ids))
            else:
                trace_domain.append(('mass_mailing_id', '=', self.id))
            done = {row['res_id'] for row in self.env['mailing.trace'].search_read(trace_domain, ['res_id'])}
        seen = set()
        for row in candidates:
            email = row['email_normalized']
            blacklisted = row['is_blacklisted'] and self.use_exclusion_list
            if not email or blacklisted or email in opt_out:
                result['suppressed'] += 1
            elif email in seen:
                result['duplicates'] += 1
            elif row['id'] in done:
                result['already'] += 1
            else:
                seen.add(email)
                result['final_ids'].append(row['id'])
        if self.ab_testing_enabled and not self.ab_testing_is_winner_mailing:
            # Odoo's own sample (mailing.mailing._get_recipients): a share of the RAW recipient count, picked among
            # the contacts no sibling of the campaign mailed yet; opt-outs and duplicates are then dropped at send
            domain = self._get_recipients_domain()
            contact_nbr = Contact.search_count(domain)
            topick = max(int(contact_nbr / 100.0 * self.ab_testing_pc), 1) if contact_nbr else 0
            mailed = self.campaign_id._get_mailing_recipients()[self.campaign_id.id] if self.campaign_id else set()
            remaining = contact_nbr
            if mailed:
                remaining = len(set(Contact.search(domain).ids) - set(mailed))
            if topick > remaining or (remaining and topick == 0):
                topick = remaining
            result['sample'] = topick
        return result

    def action_nc_calculate_audience(self):
        self.ensure_one()
        counts = self._nc_audience()
        wizard = self.env['ncollection.mailing.audience.count'].create({
            'mailing_id': self.id, 'from_lists': counts['lists'], 'added': counts['added'],
            'excluded': counts['excluded'], 'duplicates': counts['duplicates'], 'suppressed': counts['suppressed'],
            'already': counts['already'], 'final': len(counts['final_ids']), 'sample': counts['sample'] or 0})
        return {'type': 'ir.actions.act_window', 'res_model': wizard._name, 'res_id': wizard.id, 'view_mode': 'form',
                'target': 'new', 'name': self.env._("Audience")}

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
