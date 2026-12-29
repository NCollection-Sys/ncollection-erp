"""IMAP synchronisation of a mailbox (read-only by default: BODY.PEEK).

* Incremental by UID per folder; a changed UIDVALIDITY restarts the folder and
  re-matches existing rows by Message-ID (never duplicates them).
* Deduplicated by Message-ID within a mailbox (one row per e-mail and folder).
* Bodies are sanitised strictly before storage; attachments are stored as
  ir.attachment of the message, size-capped, never rendered inline.
* Contacts linked only when exactly one contact has the sender's address.
* User actions (read, star, move, trash, spam) are pushed back to the server;
  a failed push is remembered and retried at the next sync.
"""
import email
import email.policy
import encodings.aliases
import imaplib
import logging
import re
import socket

import psycopg2

from odoo import fields, models
from odoo.tools import email_normalize

from .classify import classify

_logger = logging.getLogger(__name__)

# N02: Japanese mail announces "windows-31j", Microsoft's name for cp932, which Python does not know: the message
# could not be decoded at all. The alias makes the standard codec answer for it.
encodings.aliases.aliases.setdefault('windows_31j', 'cp932')

BATCH = 100              # messages fetched per folder per run
MAX_ATTACHMENT = 25 * 1024 * 1024
FLAG_WINDOW = 500        # newest UIDs whose flags are refreshed each run
LIST_RE = re.compile(r'\((?P<flags>[^)]*)\) (?P<delim>"[^"]*"|NIL) (?P<name>.+)')
SPECIAL = {'\\sent': 'sent', '\\drafts': 'drafts', '\\junk': 'spam', '\\trash': 'trash', '\\archive': 'archive'}
BY_NAME = {'inbox': 'inbox', 'sent': 'sent', 'sent items': 'sent', 'sent messages': 'sent', 'drafts': 'drafts',
           'junk': 'spam', 'spam': 'spam', 'junk e-mail': 'spam', 'trash': 'trash', 'deleted items': 'trash',
           'deleted messages': 'trash', 'archive': 'archive'}


def _quote(name):
    return '"%s"' % name.replace('\\', '\\\\').replace('"', '\\"')


def _parse_list(line):
    if isinstance(line, bytes):
        line = line.decode('utf-8', 'replace')
    m = LIST_RE.match(line or '')
    if not m:
        return None
    name = m.group('name').strip()
    if name.startswith('"') and name.endswith('"'):
        name = name[1:-1].replace('\\"', '"').replace('\\\\', '\\')
    flags = m.group('flags').lower().split()
    return name, flags


class NcMailboxSync(models.Model):
    _inherit = 'nc.mail.mailbox'

    def _nc_public_error(self, exc):
        return {
            'auth': self.env._(
                'The mail server refused the sign-in. Ask an administrator to check the incoming mail server.'),
            'tls': self.env._('A secure (SSL/TLS) connection to the mail server could not be established.'),
            'timeout': self.env._('The mail server did not answer in time. The next synchronisation will try again.'),
            'connect': self.env._('The mail server could not be reached.'),
            'dns': self.env._('The name of the mail server could not be found. Check the server address.'),
            'mailbox': self.env._('The mail server refused to open this mailbox or one of its folders.'),
        }.get(_nc_error_kind(exc), self.env._('Synchronisation failed. The details are in the server log.'))

    def _nc_sync(self):
        """Runs as superuser (cron / after the caller's checks)."""
        self.ensure_one()
        self.write({'last_attempt': fields.Datetime.now()})
        if not self._nc_is_connected():
            self.write({'sync_state': 'not_connected'})
            return False
        conn = None
        try:
            with self.env.cr.savepoint():
                conn = self.fetchmail_server_id._connect__()
                self._nc_sync_folders(conn)
                for folder in self.folder_ids.filtered('imap_name'):
                    self._nc_sync_folder(conn, folder)
                self.write({'sync_state': 'ok', 'last_sync': fields.Datetime.now(), 'last_error': False})
            return True
        except Exception as exc:  # noqa: BLE001 - reported on the mailbox, never raised to the cron
            _logger.warning('mail workspace: mailbox %s sync failed: %s', self.id, exc)
            self.env.invalidate_all()
            # members see a fixed explanation; the raw upstream text (host names, the login) stays in the server log
            self.write({'sync_state': 'error', 'last_error': self._nc_public_error(exc)})
            return False
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    _logger.debug('mail workspace: IMAP logout failed', exc_info=True)

    def _nc_sync_folders(self, conn):
        typ, data = conn.list()
        if typ != 'OK':
            return
        Folder = self.env['nc.mail.folder']
        for raw in data or []:
            parsed = _parse_list(raw)
            if not parsed:
                continue
            name, flags = parsed
            if '\\noselect' in flags or '\\nonexistent' in flags:
                continue
            kind = next((SPECIAL[f] for f in flags if f in SPECIAL), None) \
                or BY_NAME.get(name.split('/')[-1].split('.')[-1].strip().lower(), 'custom')
            folder = self.folder_ids.filtered(lambda f, n=name: f.imap_name == n)[:1]
            if not folder and kind != 'custom':
                folder = self.folder_ids.filtered(lambda f, k=kind: f.kind == k and not f.imap_name)[:1]
            if folder:
                if folder.imap_name != name:
                    folder.imap_name = name
            else:
                Folder.create({'mailbox_id': self.id, 'name': name.split('/')[-1], 'imap_name': name,
                               'kind': kind, 'sequence': 30})

    def _nc_sync_folder(self, conn, folder):
        typ, _data = conn.select(_quote(folder.imap_name), readonly=True)
        if typ != 'OK':
            return
        validity = (conn.untagged_responses.get('UIDVALIDITY') or [b''])[0]
        validity = validity.decode() if isinstance(validity, bytes) else str(validity or '')
        if folder.uidvalidity and validity and folder.uidvalidity != validity:
            # server renumbered the folder: forget UIDs, keep rows (re-matched by Message-ID)
            self.env['nc.mail.message'].search([('folder_id', '=', folder.id)]).write({'uid': 0})
            folder.last_uid = 0
        folder.uidvalidity = validity
        typ, data = conn.uid('search', None, 'UID %d:*' % (folder.last_uid + 1))
        uids = sorted(int(u) for u in (data[0] or b'').split() if int(u) > folder.last_uid) if typ == 'OK' else []
        for uid in uids[:BATCH]:
            typ, parts = conn.uid('fetch', str(uid), '(UID FLAGS INTERNALDATE BODY.PEEK[])')
            if typ != 'OK' or not parts or not isinstance(parts[0], tuple):
                continue
            meta, raw = parts[0]
            flags = meta.decode('utf-8', 'replace').lower() if isinstance(meta, bytes) else str(meta).lower()
            # N02: ONE message never stops the mailbox. A storage error used to abort the whole sync, roll back every
            # message imported before it, and leave last_uid where it was: the same message failed on every run and
            # the Inbox never received anything newer.
            try:
                with self.env.cr.savepoint():
                    self._nc_store(folder, uid, raw, flags)
            except (psycopg2.OperationalError, OSError) as exc:
                # transient (lock, serialization, disk): stop here WITHOUT advancing last_uid, next run retries it
                _logger.warning('mail workspace: UID %s in folder %s postponed: %s', uid, folder.id,
                                type(exc).__name__)
                break
            except Exception as exc:  # noqa: BLE001 - logged with its type, the folder continues
                _logger.warning('mail workspace: cannot store UID %s in folder %s: %s', uid, folder.id,
                                type(exc).__name__)
            folder.last_uid = uid
        self._nc_refresh_flags(conn, folder)
        self._nc_retry_pending(conn, folder)

    def _nc_refresh_flags(self, conn, folder):
        Message = self.env['nc.mail.message']
        rows = Message.search([('folder_id', '=', folder.id), ('uid', '>', 0)], order='uid desc', limit=FLAG_WINDOW)
        if not rows:
            return
        typ, data = conn.uid('fetch', '%d:%d' % (min(rows.mapped('uid')), max(rows.mapped('uid'))), '(UID FLAGS)')
        if typ != 'OK':
            return
        present = {}
        for item in data or []:
            text = item.decode('utf-8', 'replace') if isinstance(item, bytes) else str(item)
            m = re.search(r'UID (\d+)', text)
            if m:
                present[int(m.group(1))] = text.lower()
        for msg in rows.filtered(lambda r: not r.pending_imap):
            flags = present.get(msg.uid)
            if flags is None:
                # expunged or moved on the server by another client: leave the folder
                msg.write({'uid': 0, 'folder_id': False})
                continue
            vals = {'is_read': '\\seen' in flags, 'starred': '\\flagged' in flags}
            if any(msg[k] != v for k, v in vals.items()):
                msg.write(vals)

    def _nc_store(self, folder, uid, raw, flags):
        Message = self.env['nc.mail.message']
        try:
            parsed = email.message_from_bytes(raw, policy=email.policy.SMTP)
            vals = self.env['mail.thread'].message_parse(parsed, save_original=False)
        except Exception as exc:  # noqa: BLE001 - one unreadable e-mail must not stop the folder
            _logger.warning('mail workspace: cannot parse UID %s in folder %s: %s: %s', uid, folder.id,
                            type(exc).__name__, str(exc)[:120])
            return
        message_id = (vals.get('message_id') or '').strip()
        existing = Message.search([('mailbox_id', '=', self.id), ('message_id', '=', message_id),
                                   ('direction', '=', 'in')], limit=1) if message_id else Message
        common = {'folder_id': folder.id, 'uid': uid, 'is_read': '\\seen' in flags, 'starred': '\\flagged' in flags}
        if existing:
            # the same e-mail seen again (another folder, a re-sync): one row, never a second reply
            if folder.kind in ('sent', 'drafts') and existing.nc_kind != 'outgoing':
                common['nc_kind'] = 'outgoing'
            existing.write(common)
            return
        # REQ-05: a provider copy of an e-mail this database already recorded as sent (composer, Contact e-mail,
        # campaign) is the SAME logical e-mail: noted on that row, never stored again. That is the provider's Sent
        # folder, and also the Inbox when the mailbox's own address was a recipient (measured on Fresh Origin: 342
        # Inbox copies of its Contact e-mails). The provider row is not adopted (uid stays 0).
        ours = Message.browse()
        # message_parse INVENTS a Message-ID for a message that has none: only the real header identifies it
        if (parsed.get('Message-ID') or '').strip():
            ours = Message.search([('mailbox_id', '=', self.id), ('direction', '=', 'out'),
                                   ('message_id', '=', message_id)], limit=1)
        elif folder.kind == 'sent':
            ours = Message._nc_match_without_id(self, vals)     # the weaker match: the Sent folder only
        if ours:
            if not ours.nc_provider_copy:
                ours.nc_provider_copy = True
            return
        in_reply_to = (vals.get('in_reply_to') or '').strip()
        references = (vals.get('references') or '').strip()
        refs = references.split()
        parent = Message.search([('mailbox_id', '=', self.id), ('message_id', 'in', [in_reply_to] + refs)],
                                limit=1) if (in_reply_to or refs) else Message
        thread_key = parent.thread_key or (refs[0] if refs else in_reply_to) or message_id
        sender = email_normalize(vals.get('email_from') or '')
        kind = classify(
            sender=vals.get('email_from') or '', own_addresses=self._nc_own_addresses(), folder_kind=folder.kind,
            has_parent=bool(parent), in_reply_to=in_reply_to, references=references, parsed=parsed,
            same_id_written_here=bool(message_id) and bool(Message.search_count(
                [('mailbox_id', '=', self.id), ('message_id', '=', message_id), ('direction', '=', 'out')], limit=1)))
        partner = self.env['res.partner']
        if sender:
            found = partner.search([('email_normalized', '=', sender),
                                    ('company_id', 'in', [False, self.company_id.id])],
                                   limit=2)
            partner = found if len(found) == 1 else partner
        body = Message._nc_sanitize_received(vals.get('body') or '')
        msg = Message.create({
            'mailbox_id': self.id, 'folder_id': folder.id, 'direction': 'in', 'state': 'received', 'uid': uid,
            'message_id': message_id or False, 'in_reply_to': in_reply_to or False, 'references': references or False,
            'thread_key': thread_key or False, 'parent_id': parent.id or False,
            'subject': (vals.get('subject') or '').replace('\r', ' ').replace('\n', ' ')[:500],
            'email_from': vals.get('email_from') or '', 'email_to': vals.get('to') or '',
            'email_cc': vals.get('cc') or '', 'date': vals.get('date') or fields.Datetime.now(),
            'body_html': body, 'body_arch': body, 'is_read': common['is_read'], 'starred': common['starred'],
            'partner_id': partner.id or False, 'nc_kind': kind,
        })
        if parent and parent.direction == 'out' and kind == 'reply':
            parent.replied = True
        if kind == 'reply':
            # Email Status (ncollection_mass_mailing): the e-mail this person answers, campaign or individual
            Message._nc_note_reply([in_reply_to] + refs, sender, vals.get('date'))
        if kind == 'bounce':
            # REQ-05: a delivery report names the e-mail it is about (In-Reply-To / References, or the returned
            # headers inside the report). Only OUR outgoing rows in THIS mailbox are touched, and only on proof of a
            # permanent failure from a mail system (outgoing._nc_apply_delivery_failure).
            from .classify import returned_message_ids
            ids = [i for i in [in_reply_to] + refs + returned_message_ids(parsed) if i]
            if ids:
                sent = Message.search([('mailbox_id', '=', self.id), ('direction', '=', 'out'),
                                       ('message_id', 'in', ids)])
                sent._nc_apply_delivery_failure(msg, parsed, ids)
        attachments = []
        for att in vals.get('attachments') or []:
            content = _nc_attachment_bytes(att.content)
            if len(content) > MAX_ATTACHMENT:
                continue
            attachments.append({'name': (att.fname or self.env._('attachment'))[:200], 'raw': content,
                                'res_model': 'nc.mail.message', 'res_id': msg.id})
        if attachments:
            msg.attachment_ids = [(6, 0, self.env['ir.attachment'].create(attachments).ids)]


class NcMailMessageImap(models.Model):
    _inherit = 'nc.mail.message'

    def _nc_with_conn(self, mailbox, callback):
        if not mailbox._nc_is_connected():
            return False
        conn = None
        try:
            conn = mailbox.fetchmail_server_id._connect__()
            return callback(conn)
        except Exception as exc:  # noqa: BLE001
            _logger.info('mail workspace: server update deferred for mailbox %s: %s', mailbox.id, exc)
            return False
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    _logger.debug('mail workspace: IMAP logout failed', exc_info=True)

    def _nc_push_flags(self, flag, value):
        """Superuser, after the caller's membership check."""
        for (box, folder), msgs in self.grouped(lambda m: (m.mailbox_id, m.folder_id)).items():
            if not folder.imap_name:
                continue
            uids = ','.join(str(u) for u in msgs.mapped('uid') if u)

            def push(conn, folder=folder, uids=uids):
                conn.select(_quote(folder.imap_name))
                return conn.uid('store', uids, '+FLAGS' if value else '-FLAGS', '(%s)' % flag)[0] == 'OK'
            if uids and not self._nc_with_conn(box, push):
                msgs.write({'pending_imap': 'flags'})

    def _nc_push_move(self, target):
        """Superuser, after the caller's membership check. Local move always
        happens; the server move is applied now or at the next sync."""
        for (box, folder), msgs in self.grouped(lambda m: (m.mailbox_id, m.folder_id)).items():
            on_server = msgs.filtered('uid')
            if on_server and folder.imap_name and target.imap_name:
                uids = ','.join(str(u) for u in on_server.mapped('uid'))

                def move(conn, folder=folder, uids=uids):
                    conn.select(_quote(folder.imap_name))
                    if conn.uid('copy', uids, _quote(target.imap_name))[0] != 'OK':
                        return False
                    conn.uid('store', uids, '+FLAGS', '(\\Deleted)')
                    conn.expunge()
                    return True
                if self._nc_with_conn(box, move):
                    # the copy gets a new UID in the target; the next sync re-links it by Message-ID
                    on_server.write({'uid': 0})
                else:
                    # remember where it really is on the server; retried at the next sync
                    for m in on_server:
                        m.write({'pending_imap': 'move:%d:%d:%d' % (folder.id, m.uid, target.id), 'uid': 0})
            msgs.write({'folder_id': target.id})


class NcMailboxRetry(models.Model):
    _inherit = 'nc.mail.mailbox'

    def _nc_retry_pending(self, conn, folder):
        pending = self.env['nc.mail.message'].search([('mailbox_id', '=', self.id), ('pending_imap', '!=', False)],
                                                     limit=200)
        for msg in pending:
            kind = msg.pending_imap
            msg.pending_imap = False
            if kind.startswith('move:'):
                src_id, uid, dst_id = (int(x) for x in kind.split(':')[1:])
                src, dst = self.env['nc.mail.folder'].browse([src_id, dst_id])
                if src.exists() and dst.exists() and src.imap_name and dst.imap_name:
                    conn.select(_quote(src.imap_name))
                    if conn.uid('copy', str(uid), _quote(dst.imap_name))[0] == 'OK':
                        conn.uid('store', str(uid), '+FLAGS', '(\\Deleted)')
                        conn.expunge()
                    else:
                        msg.pending_imap = kind
                continue
            if kind == 'flags' and msg.uid and msg.folder_id.imap_name:
                conn.select(_quote(msg.folder_id.imap_name))
                conn.uid('store', str(msg.uid), '+FLAGS' if msg.is_read else '-FLAGS', '(\\Seen)')
                conn.uid('store', str(msg.uid), '+FLAGS' if msg.starred else '-FLAGS', '(\\Flagged)')
        if pending:
            conn.select(_quote(folder.imap_name), readonly=True)


def _nc_attachment_bytes(content):
    """An attachment as bytes. A forwarded e-mail (message/rfc822) arrives as an EmailMessage: N02, its .encode()
    crashed the whole synchronisation."""
    if isinstance(content, bytes):
        return content
    if isinstance(content, email.message.Message):
        return content.as_bytes(policy=email.policy.SMTP)
    return (content or '').encode()


def _nc_error_kind(exc):
    if isinstance(exc, socket.gaierror):
        return 'dns'
    text = str(exc).lower()
    if 'auth' in text or 'login' in text or 'credential' in text or 'password' in text:
        return 'auth'
    if 'ssl' in text or 'tls' in text or 'certificate' in text:
        return 'tls'
    if 'timed out' in text or 'timeout' in text:
        return 'timeout'
    if isinstance(exc, (OSError, ConnectionError)) or 'connect' in text or 'resolve' in text:
        return 'connect'
    if isinstance(exc, imaplib.IMAP4.error):
        return 'mailbox'
    return 'other'
