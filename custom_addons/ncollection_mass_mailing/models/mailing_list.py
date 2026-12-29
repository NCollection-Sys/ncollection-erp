# -*- coding: utf-8 -*-
"""Mailing lists: their figures cover every e-mail their contacts were sent, not only the campaigns.

E-mails = the e-mails sent to the list's contacts, campaigns and individual e-mails alike, from the same set as the
dashboard and the Sent page (sent_emails.py), so the number is the number of e-mails the click opens. Bounce = the
contacts whose e-mails come back: Odoo's own counter (campaigns), or a last e-mail that was not delivered (Email
Status of the contact, whichever way it was sent). Opt-out and blacklist belong to the contact, not to an e-mail.
"""
from odoo import api, fields, models
from odoo.tools import SQL


class MailingList(models.Model):
    _inherit = 'mailing.list'

    nc_email_count = fields.Integer(
        'E-mails', compute='_compute_nc_email_count', groups='mass_mailing.group_mass_mailing_user',
        help='Every e-mail sent to the contacts of this list: campaigns and individual e-mails.')

    @api.depends('contact_ids')
    def _compute_nc_email_count(self):
        Dashboard = self.env['ncollection.marketing.dashboard']
        rows = Dashboard._nc_sent_by_list(Dashboard._nc_filters({'period': 'all'}), self._origin.ids)
        for mailing_list in self:
            mailing_list.nc_email_count = rows.get(mailing_list._origin.id, {}).get('sent', 0)

    def _compute_mailing_list_statistics(self):
        super()._compute_mailing_list_statistics()
        if not self.ids:
            return
        self.env.cr.execute(SQL(
            "SELECT s.list_id, s.contact_id, c.message_bounce > 0 FROM mailing_subscription s "
            "JOIN mailing_contact c ON c.id = s.contact_id WHERE s.list_id IN %s", tuple(self.ids)))
        members = self.env.cr.fetchall()
        last = self.env['mailing.contact']._nc_last_emails({contact_id for _list, contact_id, _bounce in members})
        failed = {row[0] for row in last if row[1] == 'failed'}
        bounced = {}
        for list_id, contact_id, bounce in members:
            if bounce or contact_id in failed:
                bounced[list_id] = bounced.get(list_id, 0) + 1
        for mailing_list in self:
            count = mailing_list.contact_count
            mailing_list.contact_pct_bounce = 100 * bounced.get(mailing_list.id, 0) / count if count else 0

    def action_view_contacts_bouncing(self):
        action = super().action_view_contacts_bouncing()
        action['domain'] = [('list_ids', 'in', self.ids),
                            '|', ('message_bounce', '>', 0), ('nc_email_state', 'in', ['failed'])]
        action['context'] = {'default_list_ids': self.ids, 'create': False}
        return action

    def action_nc_view_emails(self):
        """The e-mails counted, with their content and their status."""
        self.ensure_one()
        action = self.env['ir.actions.actions']._for_xml_id('ncollection_mass_mailing.action_nc_sent_emails')
        action['context'] = {'nc_sent': {'status': 'sent', 'title': self.name,
                                         'filters': {'period': 'all', 'list_ids': self.ids}}}
        return action
