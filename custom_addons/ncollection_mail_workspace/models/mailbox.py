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
    user_ids = fields.Many2many('res.users', string='Members', domain=[('share', '=', False)],
                                help='Only members read this mailbox and send as its address.')
    is_default = fields.Boolean('Default sender')
    signature = fields.Html(sanitize='email_outgoing')
    folder_ids = fields.One2many('nc.mail.folder', 'mailbox_id')
    sync_state = fields.Selection([
        ('not_connected', 'Not connected'), ('ok', 'Synchronised'), ('error', 'Error')],
        default='not_connected', readonly=True)
    last_sync = fields.Datetime(readonly=True)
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
        boxes = super().create(vals_list)
        boxes._nc_ensure_local_folders()
        return boxes

    def write(self, vals):
        if vals.get('email'):
            vals['email'] = email_normalize(vals['email']) or vals['email']
        return super().write(vals)

    def _compute_unread_count(self):
        groups = self.env['nc.mail.message']._read_group(
            [('mailbox_id', 'in', self.ids), ('is_read', '=', False), ('folder_kind', '=', 'inbox')],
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
