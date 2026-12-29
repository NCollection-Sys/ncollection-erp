# -*- coding: utf-8 -*-
"""Email Status of the last e-mail: what the mailboxes already know. The e-mails written in the workspace composer
become "sent" rows (their opening was never tracked), then every stored reply marks the e-mail it answers. Runs
after ncollection_mass_mailing's own step (contact e-mails). Idempotent: rows by Message-ID and recipient, and an
e-mail already marked as replied is left alone."""
from odoo import SUPERUSER_ID, api
from odoo.tools import email_normalize, email_split


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Message = env['nc.mail.message'].with_context(active_test=False)
    Track = env['nc.email.track']
    for msg in Message.search([('direction', '=', 'out'), ('state', '=', 'sent'), ('nc_origin', '=', 'workspace'),
                               ('message_id', '!=', False)]):
        addresses = {email_normalize(a) for text in (msg.email_to, msg.email_cc) for a in email_split(text or '')}
        known = set(Track.search([('message_id', '=', msg.message_id)]).mapped('email'))
        Track.create([{'email': address, 'message_id': msg.message_id, 'sent_datetime': msg.date,
                       'failed': msg.nc_bounced} for address in addresses - known - {False, None}])
    for msg in Message.search([('direction', '=', 'in'), ('nc_kind', '=', 'reply'), ('in_reply_to', '!=', False)],
                              order='id'):
        Message._nc_note_reply([msg.in_reply_to] + (msg.references or '').split(), msg.email_from, msg.date)
