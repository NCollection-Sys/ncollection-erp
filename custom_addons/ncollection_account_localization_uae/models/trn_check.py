# -*- coding: utf-8 -*-
"""Who owns a VAT number: a person's check, on record.

A TRN of the right SHAPE says nothing about whose it is, and the e-invoicing provider does not say so either (seen in
A-Cube's sandbox, 2026-12-23: another number of valid shape was accepted). The Federal Tax Authority's public TRN
lookup is the authoritative source; it offers no service we may call, so a person looks the number up and records what
it showed.

* ``verified`` needs that source, the name it showed, and an explanation when that name is not the contact's name.
  A certificate or a letter the customer sent is a document of the customer: it is recorded as ``pending``.
* **A check is about ONE number.** Another number on the contact is unchecked again, and the old check stays history.
* Rows are append-only. A new check replaces nothing; the latest one of the present number counts.
* Nothing here blocks an invoice: whether to invoice an unchecked number is the company's decision."""

import re

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain

from . import uae_identifiers

CHECKER = 'account.group_account_invoice'
RESULTS = [('verified', 'Ownership verified'), ('pending', 'Verification pending'),
           ('failed', 'Verification failed')]
SOURCES = [('fta', "Federal Tax Authority's TRN lookup"), ('certificate', 'VAT registration certificate received'),
           ('other', 'Other')]


def _plain(name):
    return re.sub(r'[\W_]+', '', name or '').casefold()


class TrnCheck(models.Model):
    _name = 'ncollection.trn.check'
    _description = 'TRN ownership check (append-only)'
    _order = 'id desc'
    _rec_name = 'trn'

    partner_id = fields.Many2one('res.partner', string='Contact', required=True, readonly=True, index=True,
                                 ondelete='cascade')
    contact_name = fields.Char(string='Contact name at the check', readonly=True)
    trn = fields.Char(string='TRN checked', required=True, readonly=True)
    result = fields.Selection(RESULTS, required=True, readonly=True)
    source = fields.Selection(SOURCES, required=True, readonly=True)
    registered_name = fields.Char(string='Name registered for this TRN', readonly=True)
    note = fields.Char(readonly=True)
    checked_at = fields.Datetime(string='Checked on', default=fields.Datetime.now, required=True, readonly=True)
    checked_by = fields.Many2one('res.users', required=True, readonly=True, default=lambda self: self.env.user)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("A TRN check is recorded with its own window on the contact."))
        return super().create(vals_list)

    def write(self, vals):
        if vals:
            raise UserError(self.env._("A TRN check is never changed. Record a new one."))
        return super().write(vals)


class ResPartner(models.Model):
    _inherit = 'res.partner'

    nc_trn_check_ids = fields.One2many('ncollection.trn.check', 'partner_id', string='TRN checks', readonly=True,
                                       groups=CHECKER)
    # never stored: a stored value could be written over RPC or imported without any check behind it
    nc_trn_ownership = fields.Selection(
        [('unchecked', 'Not checked'), ('pending', 'Verification pending'), ('failed', 'Verification failed'),
         ('verified', 'Ownership verified')], string='TRN ownership', compute='_compute_nc_trn_ownership',
        search='_search_nc_trn_ownership',
        help="Whether somebody confirmed at the Federal Tax Authority that this TRN belongs to this contact. The "
             "right number of digits does not say so.")
    nc_trn_format = fields.Selection(
        [('valid', 'Valid format'), ('unusual', 'Unusual: an e-invoice would refuse it'),
         ('invalid', 'Invalid format')], string='TRN format', compute='_compute_nc_trn_format')

    def _nc_trn_checked(self, trns):
        """``{partner: state}`` for the number ``trns`` names per partner: its latest check, made under the contact's
        present name (a renamed or merged contact is another statement)."""
        checks = self.env['ncollection.trn.check'].sudo().search([('partner_id', 'in', self._origin.ids)], order='id')
        latest = {(check.partner_id.id, check.trn): check for check in checks}
        states = {}
        for partner in self:
            check = latest.get((partner._origin.id, trns.get(partner)))
            states[partner] = trns.get(partner) and (
                check.result if check and _plain(check.contact_name) == _plain(partner.sudo().name) else 'unchecked')
        return states

    @api.depends('nc_trn', 'name', 'nc_trn_check_ids')
    def _compute_nc_trn_ownership(self):
        states = self._nc_trn_checked({partner: partner.nc_trn for partner in self})
        for partner in self:
            partner.nc_trn_ownership = states[partner]

    @api.model
    def _search_nc_trn_ownership(self, operator, value):
        if operator != 'in':
            return NotImplemented
        checked = self.env['ncollection.trn.check'].sudo().search([]).partner_id
        ids = {state: [] for state in ('pending', 'failed', 'verified')}
        for partner in checked:
            ids.get(partner.nc_trn_ownership, []).append(partner.id)
        domain = Domain('id', 'in', [i for state in ids if state in value for i in ids[state]])
        if 'unchecked' in value:
            domain |= Domain('nc_trn', '!=', False) & Domain('id', 'not in', sum(ids.values(), []))
        if False in value:
            domain |= Domain('nc_trn', '=', False)
        return domain

    @api.depends('nc_trn')
    def _compute_nc_trn_format(self):
        for partner in self:
            state, notes = uae_identifiers.trn_state(partner.nc_trn)
            partner.nc_trn_format = False if state == uae_identifiers.MISSING else (
                'unusual' if state == uae_identifiers.VALID and notes else state)

    def action_nc_trn_check(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Record a TRN check"),
                'res_model': 'ncollection.trn.check.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_partner_id': self.id}}


class TrnCheckWizard(models.TransientModel):
    _name = 'ncollection.trn.check.wizard'
    _description = 'Record a TRN check'

    partner_id = fields.Many2one('res.partner', required=True, readonly=True)
    # read as the user: a contact of another company is not readable through this window
    partner_name = fields.Char(related='partner_id.name', string='Contact name', related_sudo=False)
    # the number that was on the screen: the check is about that one, not about what the contact became meanwhile
    trn = fields.Char(string='TRN', compute='_compute_trn', store=True, readonly=False, compute_sudo=False)
    source = fields.Selection(SOURCES, required=True, default='fta')
    result = fields.Selection(RESULTS, required=True)
    registered_name = fields.Char(string='Name registered for this TRN')
    note = fields.Char()
    name_differs = fields.Boolean(compute='_compute_name_differs')

    @api.depends('partner_id')
    def _compute_trn(self):
        for wizard in self:
            wizard.partner_id.check_access('read')
            wizard.trn = wizard.partner_id.nc_trn

    @api.depends('registered_name', 'partner_id')
    def _compute_name_differs(self):
        for wizard in self:
            wizard.name_differs = bool(wizard.registered_name) and _plain(wizard.registered_name) != _plain(
                wizard.partner_name)

    def action_record(self):
        self.ensure_one()
        if not self.env.user.has_group(CHECKER):
            raise AccessError(self.env._("Only an invoicing user can record a TRN check."))
        self.partner_id.check_access('read')
        if not self.trn:
            raise UserError(self.env._("Enter the TRN on the contact first."))
        if self.trn != self.partner_id.nc_trn:
            raise UserError(self.env._("The TRN of the contact was changed meanwhile. Close this window and look the "
                                       "new number up."))
        if self.result == 'verified':
            if self.source != 'fta':
                raise ValidationError(self.env._(
                    "Only the Federal Tax Authority's own lookup verifies who owns a TRN. Record a document the "
                    "customer sent as pending."))
            if self.partner_id.nc_trn_format != 'valid':
                raise ValidationError(self.env._("This TRN does not have the format of a VAT registration number."))
            if not (self.registered_name or '').strip():
                raise ValidationError(self.env._("Enter the name the lookup showed for this TRN."))
            if self.name_differs and not (self.note or '').strip():
                raise ValidationError(self.env._(
                    "The registered name is not the contact's name. Say in the note why it is the same business, or "
                    "record the check as failed."))
        elif self.result == 'failed' and not (self.note or '').strip():
            raise ValidationError(self.env._("Say in the note what did not match."))
        self.env['ncollection.trn.check'].sudo().create({
            'partner_id': self.partner_id.id, 'contact_name': self.partner_id.name, 'trn': self.trn,
            'result': self.result, 'source': self.source,
            'registered_name': (self.registered_name or '').strip(), 'note': (self.note or '').strip(),
            'checked_by': self.env.uid, 'checked_at': fields.Datetime.now()})
        return {'type': 'ir.actions.act_window_close'}
