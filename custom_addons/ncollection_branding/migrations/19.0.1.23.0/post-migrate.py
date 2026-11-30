# -*- coding: utf-8 -*-
"""Requirement 02: the vendor's name leaves what users read in the chatter.

* The creation notices Odoo wrote with the model's description ("NCollection Tenant Company created", "NCollection
  Subscription created"): the descriptions no longer carry the vendor prefix, and the notices already written get the
  same wording. ONLY that exact system notice is reworded (``<p>NCollection <words> created</p>``, message type
  notification): its author, date, record and every other message are untouched, nothing human-written changes.
* The system user is re-identified (_nc_sync_bot: the vendor's or the shipped product's name only, never a name an
  administrator chose) and the module-shipped mail templates get the system's name (_nc_unbrand).
Through the ORM, idempotent.
"""
import logging
import re

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)
NOTICE = re.compile(r'<p>NCollection:? ([^<>]{1,120}) created</p>')


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    changed = 0
    messages = env['mail.message'].sudo().search([
        ('message_type', '=', 'notification'), ('body', 'like', 'NCollection%created')])
    for message in messages:
        match = NOTICE.fullmatch(str(message.body or '').strip())
        if match:
            message.write({'body': '<p>%s created</p>' % match.group(1)})
            changed += 1
    Content = env['ncollection.vendor.content']
    Content._nc_unbrand()
    Content._nc_sync_bot_avatar()
    _logger.info("Requirement 02: %d creation notices reworded", changed)
