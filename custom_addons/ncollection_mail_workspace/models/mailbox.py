"""A mailbox = one address the workspace reads and sends as.

No second server configuration: reading uses an existing incoming mail server
(``fetchmail.server``, IMAP), sending an existing outgoing one
(``ir.mail_server``). Credentials stay where Odoo keeps them and are never
returned to the browser; a mailbox only points at them."""
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import email_normalize

_logger = logging.getLogger(__name__)

FOLDER_KINDS = [
    ('inbox', 'Inbox'), ('drafts', 'Drafts'), ('scheduled', 'Scheduled'), ('sent', 'Sent'),
    ('spam', 'Spam'), ('trash', 'Trash'), ('archive', 'Archive'), ('custom', 'Folder'),
]
MANAGER = 'ncollection_mail_workspace.group_mail_workspace_manager'


class NcMailbox(models.Model):
    _name = 'nc.mail.mailbox'
    _description = 'Mailbox'
    _order = 'sequence, name'

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    email = fields.Char('E-mail address', required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company)
    fetchmail_server_id = fields.Many2one(
        'fetchmail.server', string='Incoming mail server (IMAP)',
        domain=[('server_type', '=', 'imap')], ondelete='set null')
    mail_server_id = fields.Many2one('ir.mail_server', string='Outgoing mail server (SMTP)', ondelete='set null')
    # D3: both server models are readable only by Settings administrators, so a Mailbox Manager could not pick a
    # server. These choices expose an id and a NAME only (never host, user or password) and are checked on write.
    nc_incoming_server = fields.Selection(
        selection='_nc_incoming_server_selection', string='Incoming mail server',
        compute='_compute_nc_server_choice', inverse='_inverse_nc_incoming_server')
    nc_outgoing_server = fields.Selection(
        selection='_nc_outgoing_server_selection', string='Outgoing mail server',
        compute='_compute_nc_server_choice', inverse='_inverse_nc_outgoing_server')
    user_ids = fields.Many2many('res.users', string='Members', domain=[('share', '=', False)],
                                help='Only members read this mailbox and send as its address.')
    is_default = fields.Boolean('Default sender')
    signature = fields.Html(sanitize='email_outgoing')
    folder_ids = fields.One2many('nc.mail.folder', 'mailbox_id')
    sync_state = fields.Selection([
        ('not_connected', 'Not connected'), ('ok', 'Synchronised'), ('error', 'Error')],
        default='not_connected', readonly=True)
    last_sync = fields.Datetime(readonly=True)
    last_attempt = fields.Datetime('Last attempt', readonly=True)
    last_error = fields.Char(readonly=True)
    unread_count = fields.Integer(compute='_compute_unread_count')

    _email_company_unique = models.Constraint('UNIQUE(email, company_id)', 'This address already has a mailbox.')

    @api.constrains('email')
    def _check_email(self):
        for box in self:
            if not email_normalize(box.email or ''):
                raise ValidationError(self.env._('"%s" is not a valid e-mail address.', box.email))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('email'):
                vals['email'] = email_normalize(vals['email']) or vals['email']
        for vals in vals_list:
            self._nc_check_server_vals(vals)
            # N02: a mailbox created with no member was shown to nobody: its creator reads it from the start
            if not vals.get('user_ids') and not self.env.su and not self.env.user._is_public():
                vals['user_ids'] = [(4, self.env.uid)]
        boxes = super().create(vals_list)
        boxes._nc_ensure_local_folders()
        return boxes

    def write(self, vals):
        if vals.get('email'):
            vals['email'] = email_normalize(vals['email']) or vals['email']
        self._nc_check_server_vals(vals)
        return super().write(vals)

    def _nc_check_server_vals(self, vals):
        """D3 review: who may attach which server, on EVERY path (form choice, RPC on the raw field). A Settings
        administrator may attach any server. A Mailbox Manager only an ACTIVE server that no other mailbox uses:
        servers are database-wide (no company), so attaching one already read or sent through by another mailbox
        would let this mailbox read that mail or send as it."""
        if self.env.su or self.env.user.has_group('base.group_system'):
            return
        for field, model in (('fetchmail_server_id', 'fetchmail.server'), ('mail_server_id', 'ir.mail_server')):
            server_id = vals.get(field)
            if not server_id or (self and all(box.sudo()[field].id == server_id for box in self)):
                continue        # cleared, or unchanged on every record written
            server = self.env[model].sudo().with_context(active_test=False).browse(server_id).exists()
            taken = self.sudo().with_context(active_test=False).search_count(
                [(field, '=', server_id), ('id', 'not in', self.ids)])
            if not server or not server.active or taken:
                raise ValidationError(self.env._(
                    'This mail server is archived or already used by another mailbox. '
                    'Ask a Settings administrator to attach it.'))
            if model == 'fetchmail.server' and server.object_id:
                # the mail gateway of another application (helpdesk, leads, ...) reads this account: a Mailbox
                # Manager may not open its folders through a mailbox
                raise ValidationError(self.env._(
                    'This mail server feeds another application. Ask a Settings administrator to attach it.'))

    @api.model
    def _nc_incoming_server_selection(self):
        servers = self.env['fetchmail.server'].sudo().with_context(active_test=False).search(
            [('server_type', '=', 'imap')], order='name, id')
        return [(str(s.id), s.name) for s in servers]

    @api.model
    def _nc_outgoing_server_selection(self):
        servers = self.env['ir.mail_server'].sudo().with_context(active_test=False).search(
            [('active', 'in', (True, False))], order='sequence, name, id')
        return [(str(s.id), s.name) for s in servers]

    @api.depends('fetchmail_server_id', 'mail_server_id')
    def _compute_nc_server_choice(self):
        for box in self:
            sbox = box.sudo()
            server = sbox.fetchmail_server_id
            # a server later switched away from IMAP is not a choice any more: shown empty, never an error
            box.nc_incoming_server = str(server.id) if server and server.server_type == 'imap' else False
            box.nc_outgoing_server = str(sbox.mail_server_id.id) if sbox.mail_server_id else False

    def _nc_choice_id(self, value, allowed):
        if not value:
            return False
        if value not in dict(allowed):
            raise ValidationError(self.env._('This mail server cannot be used for a mailbox.'))
        return int(value)

    def _inverse_nc_incoming_server(self):
        allowed = self._nc_incoming_server_selection()
        for box in self:
            box.fetchmail_server_id = self._nc_choice_id(box.nc_incoming_server, allowed)

    def _inverse_nc_outgoing_server(self):
        allowed = self._nc_outgoing_server_selection()
        for box in self:
            box.mail_server_id = self._nc_choice_id(box.nc_outgoing_server, allowed)

    @api.constrains('fetchmail_server_id')
    def _check_incoming_server(self):
        # the direct field too (RPC): reading needs an IMAP server, never a POP or local one
        for box in self.sudo():
            if box.fetchmail_server_id and box.fetchmail_server_id.server_type != 'imap':
                raise ValidationError(self.env._('The incoming mail server of a mailbox must be an IMAP server.'))

    def _compute_unread_count(self):
        groups = self.env['nc.mail.message']._read_group(
            [('mailbox_id', 'in', self.ids), ('is_read', '=', False), ('folder_kind', '=', 'inbox'),
             ('nc_kind', '!=', 'outgoing')],
            ['mailbox_id'], ['__count'])
        counts = {box.id: n for box, n in groups}
        for box in self:
            box.unread_count = counts.get(box.id, 0)

    def _nc_ensure_local_folders(self):
        """Every mailbox shows the standard folders, connected or not."""
        Folder = self.env['nc.mail.folder'].sudo()
        for box in self:
            have = set(box.sudo().folder_ids.mapped('kind'))
            for seq, (kind, label) in enumerate(FOLDER_KINDS[:6]):
                if kind not in have:
                    Folder.create({'mailbox_id': box.id, 'name': label, 'kind': kind, 'sequence': seq})

    def _nc_own_addresses(self):
        """The workspace's own sending addresses for this mailbox's company (R04-C): mail FROM one of them is the
        company's own message coming back (a sent copy, the company address in To/Cc), never a customer's."""
        self.ensure_one()
        boxes = self.sudo().search([('company_id', 'in', [False, self.company_id.id])])
        return {a for a in (email_normalize(b.email or '') for b in boxes) if a}

    def _nc_folder(self, kind):
        self.ensure_one()
        return self.sudo().folder_ids.filtered(lambda f: f.kind == kind)[:1]

    def _nc_is_connected(self):
        self.ensure_one()
        server = self.sudo().fetchmail_server_id
        return bool(server and server.active and server.state == 'done' and server.server_type == 'imap')

    @api.model
    def _nc_my_mailboxes(self):
        return self.search([('user_ids', 'in', self.env.uid)])

    def nc_join(self):
        """N02: a Mailbox Manager adds himself to a mailbox of his companies (what the form's Members tab already
        allows him), so a mailbox nobody had joined becomes readable in the Inbox."""
        if not self.env.user.has_group(MANAGER):
            raise UserError(self.env._('Only a Mailbox Manager can join a mailbox.'))
        self.check_access('write')
        self.write({'user_ids': [(4, self.env.uid)]})
        return True

    def _nc_check_member(self):
        """Server-side membership check (being a manager does not make one a sender)."""
        for box in self:
            if self.env.user not in box.sudo().user_ids:
                raise UserError(self.env._('You are not a member of the mailbox %s.', box.email))

    def action_sync_now(self):
        self.check_access('read')
        is_manager = self.env.user.has_group(MANAGER)
        for box in self:
            if not is_manager:
                box._nc_check_member()
            box.sudo()._nc_sync()
        return True

    @api.model
    def _cron_sync(self):
        for box in self.sudo().search([('fetchmail_server_id', '!=', False)]):
            try:
                box._nc_sync()
                self.env['ir.cron']._commit_progress(1)
            except Exception:  # noqa: BLE001 - one bad mailbox must not stop the others
                self.env.cr.rollback()
                _logger.exception('mail workspace: sync of mailbox %s failed', box.id)
