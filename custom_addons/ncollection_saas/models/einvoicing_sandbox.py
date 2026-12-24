# -*- coding: utf-8 -*-
"""Which test company (legal entity) of the operator's A-Cube SANDBOX account a tenant is, decided on the tenant form.

The adapter obeys a file on the server and nothing a tenant can write (ncollection_uae_einvoicing_acube/lib/acube.py):
database, its ``database.uuid``, company, TIN, legal entity. This model is where the operator makes that decision; the
file is written from it. Only the SANDBOX file: production is not reachable from here. The A-Cube login is not here
either, only whether the server has one."""
import fcntl
import json
import logging
import os
import re
import time

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .einvoicing_switch import ADAPTER

_logger = logging.getLogger(__name__)

BINDINGS_ENV = 'NC_ACUBE_BINDINGS_FILE_SANDBOX'
ACCOUNT_ENV = 'NC_ACUBE_ACCOUNT_FILE_SANDBOX'
_PLATFORM_GROUP = 'ncollection_subscription.group_platform_admin'
_UUID_RE = re.compile(r'[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}')
_LINK_FIELDS = {'tenant_id', 'database_name', 'database_uuid', 'remote_company_id', 'check_state', 'check_message',
                'checked_at'}
_INSTALLING = ('queued', 'preflight', 'running', 'verifying')
WAIT_SECONDS = 8


class EInvoicingSandboxIdentity(models.Model):
    _name = 'ncollection.einvoicing.sandbox.identity'
    _description = 'A-Cube Sandbox Test Company'
    _order = 'name, id'

    name = fields.Char(string='Registered name', required=True)
    tin = fields.Char(string='TIN', required=True, help="10 digits, as registered in the A-Cube Sandbox.")
    trn = fields.Char(string='VAT TRN', required=True, help="15 digits, as registered in the A-Cube Sandbox.")
    entity_uuid = fields.Char(string='Legal entity ID', required=True, help="A-Cube's own identifier of it.")
    tenant_id = fields.Many2one('ncollection.tenant', string='Used by', readonly=True, copy=False,
                                ondelete='set null')
    database_name = fields.Char(readonly=True, copy=False)
    database_uuid = fields.Char(readonly=True, copy=False)
    remote_company_id = fields.Integer(readonly=True, copy=False)
    check_state = fields.Selection(
        [('queued', 'Checking'), ('ok', 'Connected'), ('failed', 'Failed')], string='Connection', readonly=True,
        copy=False)
    check_message = fields.Char(string='Answer', readonly=True, copy=False)
    checked_at = fields.Datetime(readonly=True, copy=False)

    _tin_unique = models.Constraint('UNIQUE(tin)', 'This test company is already registered.')
    _entity_unique = models.Constraint('UNIQUE(entity_uuid)', 'This legal entity is already registered.')
    _tenant_unique = models.Constraint('UNIQUE(tenant_id)', 'This tenant is already linked to a test company.')

    @api.constrains('tin', 'trn', 'entity_uuid')
    def _check_identity(self):
        for identity in self:
            if not re.fullmatch(r'\d{10}', identity.tin or ''):
                raise ValidationError(self.env._("A TIN has 10 digits."))
            if not re.fullmatch(r'\d{15}', identity.trn or ''):
                raise ValidationError(self.env._("A VAT TRN has 15 digits."))
            if not _UUID_RE.fullmatch(identity.entity_uuid or ''):
                raise ValidationError(self.env._("The legal entity ID is not one of A-Cube's (small letters)."))

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_guard_link(*vals_list)
        for vals in vals_list:
            for name in ('tin', 'trn', 'entity_uuid'):
                if vals.get(name):
                    vals[name] = vals[name].strip().lower()
        records = super().create(vals_list)
        # a default from the context is not in vals
        if not self.env.su and any(record[name] for record in records for name in _LINK_FIELDS):
            raise AccessError(self.env._("A tenant is linked from its own form only."))
        return records

    def write(self, vals):
        self._nc_guard_link(vals)
        if {'name', 'tin', 'trn', 'entity_uuid'} & set(vals) and self.filtered('tenant_id'):
            raise UserError(self.env._("This test company is in use. Unlink the tenant first."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _nc_unlink_free_only(self):
        if self.filtered('tenant_id'):
            raise UserError(self.env._("This test company is in use. Unlink the tenant first."))

    def _nc_guard_link(self, *vals_list):
        if not self.env.su and any(_LINK_FIELDS & set(vals) for vals in vals_list):
            raise AccessError(self.env._("A tenant is linked from its own form only."))

    # ------------------------------------------------------------------ the server's file
    def _nc_store_binding(self, database):
        """Bring the ONE line of this test company in the server's file up to date; every other line stays as it is.

        The caller holds this record's row lock, so what it knows of this record is current; of other records it may
        not be (one snapshot per request), so nothing is written about them. A rollback takes the line back."""
        self.ensure_one()
        path = os.environ.get(BINDINGS_ENV)
        if not path:
            raise UserError(self.env._("The A-Cube Sandbox is not set up on this server."))
        row = None
        if self.tenant_id:
            row = {'uuid': self.database_uuid, 'companies': {str(self.remote_company_id): {
                'tin': self.tin, 'entities': [self.entity_uuid]}}}
        entity = self.entity_uuid

        def change(data):
            kept = {db: line for db, line in data.items()
                    if db != database and entity not in self._nc_entities_of(line)}
            return dict(kept, **({database: row} if row else {}))

        def mine(data):
            return {db: line for db, line in data.items() if db == database or entity in self._nc_entities_of(line)}
        before = {}
        self._nc_edit_bindings(path, lambda data: before.update(mine(data)) or change(data))

        def take_back():
            try:
                self._nc_edit_bindings(path, lambda data: dict(
                    {db: line for db, line in data.items() if db not in mine(data)}, **before))
            except UserError:
                _logger.error("An A-Cube Sandbox link was rolled back, but its line in the server's file was not.")
        self.env.cr.postrollback.add(take_back)

    @api.model
    def _nc_edit_bindings(self, path, change):
        try:
            with open(path + '.lock', 'w', encoding='utf-8') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                data = change(self._nc_read_bindings(path))
                with open(path + '.new', 'w', encoding='utf-8') as out:
                    json.dump(data, out)
                os.replace(path + '.new', path)
        except OSError:
            raise UserError(self.env._("The server could not save the link. Nothing was changed.")) from None

    def _nc_bound_elsewhere(self, database):
        """The live tenant database this legal entity was given to outside this screen, if any."""
        self.ensure_one()
        names = [db for db, line in self._nc_read_bindings(os.environ[BINDINGS_ENV]).items()
                 if db != database and self.entity_uuid in self._nc_entities_of(line)]
        return self.env['ncollection.tenant'].sudo().search([('database_name', 'in', names)], limit=1).database_name

    @api.model
    def _nc_read_bindings(self, path):
        try:
            with open(path, encoding='utf-8') as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return {}
        except ValueError:
            raise UserError(self.env._("The server's list of links cannot be read; it was left as it is.")) from None
        return data if isinstance(data, dict) else {}

    @api.model
    def _nc_entities_of(self, row):
        companies = row.get('companies') if isinstance(row, dict) else None
        rows = companies.values() if isinstance(companies, dict) else ()
        return {uuid for company in rows if isinstance(company, dict) for uuid in company.get('entities') or ()}

    @api.model
    def _nc_login_missing(self):
        path = os.environ.get(ACCOUNT_ENV)
        return not (path and os.path.isfile(path))


class TenantEInvoicingSandbox(models.Model):
    _inherit = 'ncollection.tenant'

    nc_sandbox_identity_id = fields.Many2one(
        'ncollection.einvoicing.sandbox.identity', string='A-Cube test company', compute='_compute_nc_sandbox',
        groups=_PLATFORM_GROUP)
    nc_sandbox_state = fields.Selection(
        [('off', 'Not set up on this server'), ('installing', 'Being installed'), ('free', 'Not linked'),
         ('queued', 'Linked, checking'),
         ('ok', 'Connected'), ('failed', 'Linked, not connected')],
        string='A-Cube Sandbox', compute='_compute_nc_sandbox', groups=_PLATFORM_GROUP)
    nc_sandbox_message = fields.Char(string='A-Cube says', compute='_compute_nc_sandbox', groups=_PLATFORM_GROUP)
    nc_sandbox_offered = fields.Boolean(
        string='Sandbox link offered', compute='_compute_nc_sandbox', groups=_PLATFORM_GROUP)

    def _compute_nc_sandbox(self):
        Identity = self.env['ncollection.einvoicing.sandbox.identity']
        found = {i.tenant_id.id: i for i in Identity.sudo().search([('tenant_id', 'in', self.ids)])}
        ready = bool(os.environ.get(BINDINGS_ENV))
        for tenant in self:
            identity = found.get(tenant.id, Identity)
            tenant.nc_sandbox_identity_id = identity
            tenant.nc_sandbox_message = identity.check_message
            tenant.nc_sandbox_state = 'off' if not ready else (
                (identity.check_state or 'queued') if identity
                else 'installing' if tenant.module_install_state in _INSTALLING else 'free')
            tenant.nc_sandbox_offered = bool(identity) or (
                tenant.nc_einvoicing_state == 'on' and ADAPTER in tenant._nc_effective_module_list())

    def _nc_sandbox_identity(self):
        """This tenant's test company, locked: its line in the server's file is written from it."""
        self.ensure_one()
        self._nc_require_einvoicing_operator()
        identity = self.env['ncollection.einvoicing.sandbox.identity'].sudo().search([('tenant_id', '=', self.id)])
        if not identity:
            raise UserError(self.env._("This company is not linked to the A-Cube Sandbox."))
        identity.lock_for_update()
        return identity

    def action_nc_sandbox_open(self):
        self.ensure_one()
        self._nc_require_einvoicing_operator()
        return {
            'type': 'ir.actions.act_window', 'name': self.env._("Link to the A-Cube Sandbox"), 'target': 'new',
            'res_model': 'ncollection.tenant.einvoicing.sandbox.wizard', 'view_mode': 'form',
            'context': {'default_tenant_id': self.id},
        }

    def _nc_sandbox_link(self, identity):
        self.ensure_one()
        self._nc_require_einvoicing_operator()
        identity = identity.sudo()
        if not self.nc_sandbox_offered:
            raise UserError(self.env._("Switch on UAE e-invoicing with the A-Cube connection first."))
        if self.module_install_state in _INSTALLING:
            raise UserError(self.env._("The modules are still being installed. Try again in a few minutes."))
        if not os.environ.get(BINDINGS_ENV):
            raise UserError(self.env._("The A-Cube Sandbox is not set up on this server."))
        if identity._nc_login_missing():
            raise UserError(self.env._("The A-Cube login is not on the server. The server operator types it there."))
        # before the workspace is touched: one link at a time, for this tenant and for this test company
        self.sudo().lock_for_update()
        identity.lock_for_update()
        if (identity.tenant_id and identity.tenant_id != self) or identity._nc_bound_elsewhere(self.database_name):
            raise UserError(self.env._("%s is used by another tenant.", identity.name))
        if identity.search_count([('tenant_id', '=', self.id), ('id', '!=', identity.id)], limit=1):
            raise UserError(self.env._("This tenant is already linked to a test company."))
        other = identity.search([('id', '!=', identity.id)], limit=1)

        def party(record):
            return {'name': record.name, 'tin': record.tin, 'trn': record.trn}
        answer = self._nc_admin_call('einvoice_sandbox_link', dict(
            {'company': party(identity)}, **({'customer': party(other)} if other else {})))
        uuid, company = answer.get('database_uuid'), answer.get('company_id')
        if not isinstance(uuid, str) or not _UUID_RE.fullmatch(uuid) or type(company) is not int or company < 1:
            raise UserError(self.env._("%s sent an answer that is not understood.", self.company_name))
        identity.write({'tenant_id': self.id, 'database_name': self.database_name, 'database_uuid': uuid,
                        'remote_company_id': company, 'check_state': 'queued', 'check_message': False})
        identity.flush_recordset()  # a refused row must not leave a line in the file
        identity._nc_store_binding(self.database_name)
        self._nc_admin_note(self.env._("Linked to the A-Cube Sandbox as %s.", identity.name))
        self._nc_sandbox_ask(identity, start=True)

    def _nc_sandbox_ask(self, identity, start=False):
        """Keep what the workspace says about its connection. An unreachable workspace is an answer too."""
        try:
            answer = self._nc_admin_call('einvoice_sandbox_check', {'start': start})
        except UserError as exc:
            answer = {'state': 'failed', 'error': str(exc)}
        state = answer.get('state')
        said = [str(answer.get(key) or '')[:200] for key in ('name', 'status')] if state == 'ok' else [
            str(answer.get('error') or '')[:300]]
        identity.write({'check_state': state if state in ('ok', 'failed') else 'queued', 'checked_at':
                        fields.Datetime.now(), 'check_message': ', '.join(filter(None, said)) or False})
        return identity.check_state

    def action_nc_sandbox_check(self):
        """Put the link back on the server if it is gone (a restart empties that memory), ask A-Cube, wait briefly."""
        identity = self._nc_sandbox_identity()
        identity._nc_store_binding(identity.database_name)
        if identity._nc_login_missing():
            identity.write({'check_state': 'failed', 'check_message': self.env._(
                "The A-Cube login is not on the server. The server operator types it there.")})
            return True
        # still waiting for the worker: look again, do not ask twice
        self._nc_sandbox_ask(identity, start=identity.check_state != 'queued')
        until = time.monotonic() + WAIT_SECONDS
        while identity.check_state == 'queued' and time.monotonic() < until:
            time.sleep(1)
            self._nc_sandbox_ask(identity)
        if identity.check_state == 'queued':
            # one pending question at most (the job's identity key); a lost one is asked again
            self._nc_sandbox_ask(identity, start=True)
        return True

    def action_nc_sandbox_unlink(self):
        identity = self._nc_sandbox_identity()
        self._nc_admin_call('einvoice_sandbox_unlink')
        database = identity.database_name
        identity.write(dict.fromkeys(_LINK_FIELDS, False))
        identity.flush_recordset()
        identity._nc_store_binding(database)
        self._nc_admin_note(self.env._("Unlinked from the A-Cube Sandbox (%s).", identity.name))
        return True
