"""Email Marketing R04-C: classify the e-mails synchronised before ``nc_kind`` existed.

Their original headers were not kept, so only the stored evidence is used: the folder, the sender against the
workspace's own mailboxes, a message written here with the same Message-ID, a mail-system sender (MAILER-DAEMON /
postmaster), and the thread links. Automatic replies cannot be told apart without headers and stay new / reply.
Nothing is deleted or moved; only the label (and the derived ``is_reply``) changes. Idempotent: rows that already
carry a class are left alone.
"""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.ncollection_mail_workspace.models.classify import classify

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    # rows written here (composer) are outgoing by definition
    cr.execute("UPDATE nc_mail_message SET nc_kind = 'outgoing' WHERE direction = 'out' AND nc_kind IS NULL")
    env = api.Environment(cr, SUPERUSER_ID, {})
    Message = env['nc.mail.message'].with_context(active_test=False)
    todo = Message.search([('direction', '=', 'in'), ('nc_kind', '=', False)])
    if not todo:
        return
    written = {(r['mailbox_id'][0], r['message_id']) for r in Message.search_read(
        [('direction', '=', 'out'), ('message_id', '!=', False)], ['mailbox_id', 'message_id'])}
    own = {}
    by_kind = {}
    for msg in todo:
        box = msg.mailbox_id
        if box.id not in own:
            own[box.id] = box._nc_own_addresses()
        kind = classify(sender=msg.email_from, own_addresses=own[box.id], folder_kind=msg.folder_kind,
                        has_parent=bool(msg.parent_id), in_reply_to=msg.in_reply_to, references=msg.references,
                        same_id_written_here=(box.id, msg.message_id) in written, parsed=None)
        by_kind.setdefault(kind, []).append(msg.id)
    for kind, ids in by_kind.items():
        Message.browse(ids).write({'nc_kind': kind})
    _logger.info('mail workspace R04-C: classified %s received e-mails: %s', len(todo),
                 {k: len(v) for k, v in sorted(by_kind.items())})
