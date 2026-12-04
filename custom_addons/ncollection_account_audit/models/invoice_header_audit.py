# -*- coding: utf-8 -*-
"""R12 (release twelve): the invoice HEADER audit - one immutable row per changed header field of an invoice.

OCA ``auditlog`` cannot audit ``account.move`` itself (#431: the rule recurses about 950 frames deep), so before this
the Audit Log saw an invoice only through its lines: a change of customer, invoice date, due date, payment terms,
reference, journal or currency left no trace there. These rows close that gap with the same capture point as the
amount audit (the OUTERMOST ORM write on the invoice, ``account_move.py``), the same evidence rules (no write, no
unlink, a per-row content digest checked by ``nc_verify``) and the same readers (ACL + company rule).

What is recorded: the fields in ``HEADER_FIELDS``, as the text a person reads (a partner's name, a date), old and new.
Never a secret, never a free-text body (the note / narration is not a header fact), never a computed status.
"""
import hashlib
import json
import threading
from contextlib import contextmanager

from odoo import api, fields, models
from odoo.exceptions import UserError

from .invoice_audit import _nc_actor_consistent, client_ip

_POSTING = threading.local()


@contextmanager
def posting(cr):
    """QA-C: marks the cursor while Odoo POSTS invoices (`account.move.action_post`): every header field Odoo fills then -
    the number, dates, references - is recorded as 'System Updated During Posting', never as a user edit."""
    active = getattr(_POSTING, 'cursors', None)
    if active is None:
        active = _POSTING.cursors = set()
    key = id(cr)
    nested = key in active
    active.add(key)
    try:
        yield
    finally:
        if not nested:
            active.discard(key)


def is_posting(cr):
    return id(cr) in (getattr(_POSTING, 'cursors', None) or ())


# The invoice header facts a reader expects to see changed in an audit trail. Field NAMES of account.move; a field a
# database does not have (a module not installed) is simply skipped.
HEADER_FIELDS = (
    'partner_id', 'invoice_date', 'date', 'invoice_date_due', 'invoice_payment_term_id', 'ref',
    'payment_reference', 'journal_id', 'currency_id', 'fiscal_position_id', 'invoice_user_id', 'partner_bank_id',
    'partner_shipping_id', 'invoice_origin',
)


def header_text(record, name):
    """The value of one header field as a person reads it (stable: the same value always gives the same text)."""
    field = record._fields[name]
    value = record[name]
    if field.type == 'many2one':
        return value.display_name or '' if value else ''
    if field.type == 'date':
        return fields.Date.to_string(value) if value else ''
    return value or ''


class InvoiceHeaderAudit(models.Model):
    _name = 'ncollection.invoice.header.audit'
    _description = 'Invoice header audit entry'
    _order = 'logged_at desc, id desc'
    _rec_name = 'move_name'

    move_id = fields.Many2one('account.move', string='Invoice', readonly=True, ondelete='set null', index=True)
    res_id = fields.Integer(string='Invoice ID', readonly=True, index=True)
    move_name = fields.Char(string='Invoice number', readonly=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='restrict', index=True)
    user_id = fields.Many2one('res.users', readonly=True, ondelete='set null')
    # QA-A: the actor's id as plain data. `user_id` is a foreign key that Postgres sets to NULL when the user is
    # deleted, so a digest over it reported every row of a deleted user as altered. The digest covers this column;
    # `user_id` may only ever equal it or be empty (checked by nc_verify).
    actor_uid = fields.Integer(string='Actor user ID', readonly=True)
    user_login = fields.Char(string='User login', readonly=True)
    ip_address = fields.Char(string='IP address', readonly=True)
    logged_at = fields.Datetime(string='Timestamp', required=True, readonly=True, index=True)
    field_name = fields.Char(string='Field', required=True, readonly=True)
    field_label = fields.Char(string='Field label', readonly=True)
    old_value = fields.Char(string='Old value', readonly=True)
    new_value = fields.Char(string='New value', readonly=True)
    # QA-C: WHO changed the field - the user (it was in what they saved), Odoo while POSTING the invoice (name,
    # dates, references Odoo fills on Confirm), or Odoo recomputing it after another edit (the due date follows the
    # payment term). Covered by the digest whenever it is set (rows from before it existed have none).
    origin = fields.Selection([('user', 'User Edited'), ('posting', 'System Updated During Posting'),
                               ('system', 'System Recomputed')], readonly=True)
    digest = fields.Char(readonly=True, copy=False)

    _DIGEST_FIELDS = ('res_id', 'move_name', 'company_id', 'user_id', 'user_login', 'ip_address', 'logged_at',
                      'field_name', 'field_label', 'old_value', 'new_value')

    @api.model
    def _nc_row_digest(self, vals):
        def plain(key):
            value = vals.get(key)
            if key == 'user_id':
                value = vals.get('actor_uid') or value
            if hasattr(value, 'id'):
                return value.id
            if key == 'logged_at':
                return fields.Datetime.to_string(value) if value else ''
            return value or ('' if key not in ('res_id', 'company_id', 'user_id') else 0)
        values = [plain(key) for key in self._DIGEST_FIELDS]
        if vals.get('origin'):
            values.append(vals['origin'])
        material = json.dumps(values, separators=(',', ':'), ensure_ascii=False)
        return hashlib.sha256(material.encode('utf-8')).hexdigest()

    def nc_verify(self):
        """Ids of the rows whose stored content no longer matches their digest (altered underneath the ORM)."""
        return [row.id for row in self.sudo() if not row._nc_digest_ok() or not _nc_actor_consistent(row)]

    def _nc_digest_ok(self, actor_uid=None):
        """Does the stored digest match this row's content (with `actor_uid` as the actor when given)?"""
        self.ensure_one()
        stored = {key: self[key] for key in self._DIGEST_FIELDS}
        stored['origin'] = self.origin
        stored['actor_uid'] = self.actor_uid if actor_uid is None else actor_uid
        return self._nc_row_digest(stored) == self.digest

    @api.model
    def _nc_record_changes(self, before, after, edited=()):
        """One row per header field whose text differs between two snapshots of the same invoice. `edited` = the
        fields the caller wrote: those are the user's; any other change is Odoo's, during posting when the invoice
        was posted by this same operation."""
        during_post = is_posting(self.env.cr) or (before.get('state') != 'posted' and after.get('state') == 'posted')
        user = self.env.user
        now = fields.Datetime.now()
        ip = client_ip()
        Move = self.env['account.move']
        rows = []
        for name, (label, old) in before['header'].items():
            new = after['header'].get(name, (label, old))[1]
            if old == new:
                continue
            vals = {
                'move_id': after['id'], 'res_id': after['id'], 'move_name': after['name'],
                'company_id': after['company_id'], 'user_id': user.id, 'actor_uid': user.id, 'user_login': user.login,
                'ip_address': ip,
                'logged_at': now, 'field_name': name,
                'field_label': Move._fields[name].get_description(self.env, ['string'])['string'] or label,
                'old_value': old, 'new_value': new,
                'origin': 'posting' if during_post else ('user' if name in edited else 'system'),
            }
            vals['digest'] = self._nc_row_digest(vals)
            rows.append(vals)
        return self.sudo().create(rows) if rows else self.browse()

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("Audit entries cannot be modified."))

    def unlink(self):  # pylint: disable=method-required-super
        raise UserError(self.env._("Audit entries cannot be deleted."))  # pylint: disable=no-raise-unlink
