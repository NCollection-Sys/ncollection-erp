# -*- coding: utf-8 -*-
"""Several service providers, one route: which connection of a company sends, and how it is replaced.

THE THREE THINGS THAT USED TO BE ONE. The provider CATALOGUE is the ``adapter`` selection (installed adapter modules
only). A CONNECTION is one ``ncollection.einvoice.provider`` record: a company at one provider, in one environment,
under one account, with its own encrypted credentials, cursor, health and webhooks. The ROUTE
(``ncollection.einvoice.route``) says which connection of a company sends, with a generation that only grows.

INVARIANTS
* One outgoing connection per company, held by a partial unique index (so also for two activations at once). Stricter
  than one per environment on purpose: a workspace that exchanged test documents never sends real ones.
* A connection is prepared, checked and approved first; it sends nothing before it is activated. Nothing activates by
  itself, and only an activation administrator (``group_einvoice_operator``) approves, activates, replaces, archives.
* Once activated, the identity of a connection (company, provider, environment, account) never changes: another
  account or environment is another connection. What was sent through it is asked about there, always.
* A submission keeps the connection, account and generation it was queued for. Before a document leaves, the route is
  LOCKED and compared (lib/routing_policy.py): stale work is never sent, and never moved to another provider by
  itself.
* A replacement needs an empty table: while the old connection has a document to send, in flight, or with an unknown
  outcome, the switch is refused. The old connection is then still followed (status, received documents) until it is
  archived; its records, credentials' identity and evidence are never deleted.

LOCKS (PostgreSQL, REPEATABLE READ). Accepting a document holds the company's configuration row ``FOR SHARE``;
draining UPDATEs that row, so a document is either counted by the switch or refused. Sending holds the route row ``FOR
SHARE`` until its transaction ends; a switch takes it ``FOR UPDATE NOWAIT``, so it never happens under a document that
is on its way. A transaction whose snapshot is older than a change of either row fails to serialize and starts again.
"""

import logging

import psycopg2

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..lib import adapter_contract as contract
from ..lib import routing_policy as policy
from ..lib.routing_policy import LISTENING, OUTGOING, scope_of
from .guards import without_unsafe_defaults
from .provider_ops import MANAGER, OPERATOR
from .transport import CHANNEL, OPEN_FLOW

_logger = logging.getLogger(__name__)

STATES = [
    ('staged', 'Being prepared'),
    ('approved', 'Approved, not in use yet'),
    ('active', 'In use'),
    ('draining', 'Finishing its work'),
    ('retired', 'Replaced, still followed'),
    ('archived', 'Archived'),
    ('quarantined', 'Needs a review'),
]
CONNECTION_FIELDS = {
    'nc_link_state', 'nc_generation', 'nc_bound_adapter', 'nc_bound_environment', 'nc_bound_account',
    'nc_approved_at', 'nc_approved_by', 'nc_activated_at', 'nc_activated_by', 'nc_ended_at', 'nc_replaced_by_id',
    'nc_review_reason', 'nc_auto_activate', 'nc_check', 'nc_checked_at', 'nc_check_error', 'nc_checked_account',
}
APPOINTMENT_FIELDS = {'nc_appointment_reference', 'nc_appointment_date', 'nc_appointment_attachment_ids'}
ACTIONS = [
    ('prepared', 'Prepared'),
    ('changed', 'Changed while being prepared'),
    ('approved', 'Approved'),
    ('activated', 'Put to use'),
    ('drain', 'New e-invoices stopped for a change of provider'),
    ('resumed', 'Change of provider cancelled'),
    ('replaced', 'Replaced'),
    ('archived', 'Archived'),
    ('migrated', 'Taken over from the earlier version'),
    ('quarantined', 'Set aside for a review'),
    ('withdrawn', 'Unsent e-invoices taken back'),
    ('evidence', 'Outcome settled by written evidence'),
    ('credential', 'Credential changed'),
    ('appointed', 'Appointment recorded'),
]


class EInvoiceRoute(models.Model):
    """The control record of a company in one environment: who sends, and the generation. Only the engine writes it."""
    _name = 'ncollection.einvoice.route'
    _description = 'UAE e-invoicing route'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True, ondelete='restrict')
    environment = fields.Selection([('sandbox', 'Sandbox'), ('production', 'Production')], required=True,
                                   readonly=True)
    active_id = fields.Many2one('ncollection.einvoice.provider', string='Connection in use', readonly=True,
                                ondelete='restrict')
    generation = fields.Integer(readonly=True, required=True, default=0)
    tenant_key = fields.Char(readonly=True, help="The database this route was activated in. A copy sends nothing.")
    changed_at = fields.Datetime(string='In effect since', readonly=True)
    changed_by = fields.Many2one('res.users', readonly=True)

    _scope_unique = models.Constraint('unique(company_id, environment)', 'A company has one route per environment.')

    @api.model_create_multi
    def create(self, vals_list):
        self._nc_engine_only()
        return super().create(vals_list)

    def write(self, vals):
        self._nc_engine_only()
        return super().write(vals)

    @api.ondelete(at_uninstall=True)
    def _unlink_never(self):
        raise UserError(self.env._("The route of a company is part of its e-invoicing record and is never deleted."))

    def _nc_engine_only(self):
        if not self.env.su:
            raise UserError(self.env._("The route is changed by activating a connection only."))

    @api.model
    def _nc_tenant_key(self):
        return '%s|%s' % (self.env.cr.dbname, self.env['ir.config_parameter'].sudo().get_param('database.uuid') or '')

    @api.model
    def _nc_of(self, company, environment):
        return self.sudo().search([('company_id', '=', company.id), ('environment', '=', environment)], limit=1)

    @api.model
    def _nc_hold(self, company, environment):
        """The route in use, LOCKED until this transaction ends, as a policy route (None: there is none). The values
        come from the locking statement itself, never from a cache."""
        self.env['ncollection.einvoice.route'].flush_model()
        self.env['ncollection.einvoice.provider'].flush_model()
        self.env.cr.execute(
            'SELECT r.active_id, r.generation, r.tenant_key, p.nc_bound_adapter, p.nc_bound_account '
            'FROM ncollection_einvoice_route r JOIN ncollection_einvoice_provider p ON p.id = r.active_id '
            'WHERE r.company_id = %s AND r.environment = %s FOR SHARE OF r', (company.id, environment))
        row = self.env.cr.fetchone()
        if not row:
            return None
        connection, generation, tenant, adapter, account = row
        return policy.Route(tenant or '', company.id, environment, connection, adapter or '', account or '',
                            generation)

    def _nc_lock(self):
        """Exclusive, at once or not at all: a document that is being sent holds the route."""
        self.ensure_one()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute('SELECT id FROM ncollection_einvoice_route WHERE id = %s FOR UPDATE NOWAIT',
                                    (self.id,))
        except psycopg2.errors.LockNotAvailable:
            raise UserError(self.env._(
                "An e-invoice is being sent, or somebody else is changing the provider, at this moment. Try again in "
                "a minute.")) from None
        self.invalidate_recordset()


class EInvoiceRouteEvent(models.Model):
    _name = 'ncollection.einvoice.route.event'
    _description = 'UAE e-invoicing connection history (append-only)'
    _order = 'id desc'
    _rec_name = 'action'

    provider_id = fields.Many2one('ncollection.einvoice.provider', string='Connection', required=True, readonly=True,
                                  index=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True, ondelete='restrict')
    action = fields.Selection(ACTIONS, required=True, readonly=True)
    environment = fields.Char(readonly=True)
    generation = fields.Integer(readonly=True)
    other_id = fields.Many2one('ncollection.einvoice.provider', string='Other connection', readonly=True,
                               ondelete='restrict')
    at = fields.Datetime(default=fields.Datetime.now, readonly=True)
    actor_id = fields.Many2one('res.users', string='By', default=lambda self: self.env.user, readonly=True)
    detail = fields.Char(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(self.env._("The connection history is written by the e-invoicing engine only."))
        return super(EInvoiceRouteEvent, without_unsafe_defaults(self, ())).create(vals_list)

    def write(self, vals):
        if vals:
            raise UserError(self.env._("The connection history is append-only."))
        return super().write(vals)

    @api.ondelete(at_uninstall=True)
    def _unlink_never(self):
        raise UserError(self.env._("The connection history is append-only."))


class EInvoiceConnection(models.Model):
    _inherit = 'ncollection.einvoice.provider'
    _order = 'company_id, nc_link_state, id desc'

    nc_link_state = fields.Selection(STATES, string='Connection status', default='staged', required=True,
                                     readonly=True, copy=False, index=True)
    nc_generation = fields.Integer(string='Generation', readonly=True, copy=False,
                                   help="Grows with every activation of a company. A document queued for an earlier "
                                   "one is never sent by a later one.")
    # frozen at the first activation: what the connection IS, whatever happens to the adapter's module later
    nc_bound_adapter = fields.Char(readonly=True, copy=False)
    nc_bound_environment = fields.Char(string='Environment', readonly=True, copy=False)
    nc_bound_account = fields.Char(string='Account', readonly=True, copy=False,
                                   help="Whose account this connection speaks for. It never changes: another account "
                                   "is another connection.")
    nc_approved_at = fields.Datetime(string='Approved on', readonly=True, copy=False)
    nc_approved_by = fields.Many2one('res.users', string='Approved by', readonly=True, copy=False)
    nc_activated_at = fields.Datetime(string='In use since', readonly=True, copy=False)
    nc_activated_by = fields.Many2one('res.users', string='Put to use by', readonly=True, copy=False)
    nc_ended_at = fields.Datetime(string='Replaced on', readonly=True, copy=False)
    nc_replaced_by_id = fields.Many2one('ncollection.einvoice.provider', string='Replaced by', readonly=True,
                                        copy=False, ondelete='restrict')
    nc_review_reason = fields.Char(string='Why it needs a review', readonly=True, copy=False)
    nc_check = fields.Selection([('queued', 'Checking'), ('ok', 'Connected'), ('failed', 'Failed')],
                                string='Connection check', readonly=True, copy=False)
    nc_checked_at = fields.Datetime(string='Checked on', readonly=True, copy=False)
    nc_check_error = fields.Char(string='Check error', readonly=True, copy=False)
    nc_checked_account = fields.Char(readonly=True, copy=False, help="Whose account the last check that worked saw.")
    nc_foreign_database = fields.Boolean(compute='_compute_nc_foreign_database')
    nc_auto_activate = fields.Boolean(readonly=True, copy=False, help="The platform linked this workspace to a TEST "
                                      "company: used as soon as the provider confirmed it.")
    # the evidence that THIS company appointed THIS provider; recorded by an activation administrator
    nc_appointment_reference = fields.Char(string='Appointment reference', copy=False,
                                           help="The reference of this company's appointment of the provider, for "
                                           "example its EmaraTax request. Needed before real documents may leave.")
    nc_appointment_date = fields.Date(string='Appointed on', copy=False)
    nc_appointment_attachment_ids = fields.Many2many(
        'ir.attachment', 'ncollection_einvoice_provider_appointment_rel', 'provider_id', 'attachment_id',
        string='Appointment evidence', copy=False)

    nc_route_event_ids = fields.One2many('ncollection.einvoice.route.event', 'provider_id', readonly=True)
    nc_pending_count = fields.Integer(string='To be sent', compute='_compute_nc_counts')
    nc_unknown_count = fields.Integer(string='Outcome unknown', compute='_compute_nc_counts')
    nc_followed_count = fields.Integer(string='Sent, answer still open', compute='_compute_nc_counts')
    nc_blockers = fields.Text(string='What is still missing', compute='_compute_nc_blockers')
    nc_unsent_count = fields.Integer(compute='_compute_nc_unsent_count')
    nc_can_operate = fields.Boolean(compute='_compute_nc_can_operate')
    nc_appointment_locked = fields.Boolean(compute='_compute_nc_appointment_locked')

    _one_outgoing = models.UniqueIndex("(company_id) WHERE nc_link_state IN ('active', 'draining')",
                                       'A company sends through one connection at a time.')

    # ------------------------------------------------------------------ what a connection is
    def _nc_account_key(self):
        """Whose account the record names now. An adapter adds what else tells two of its accounts apart; never a
        secret, and never a login name."""
        self.ensure_one()
        return self.company_id.partner_id.nc_tin or ''

    def _nc_identity(self):
        self.ensure_one()
        return self.company_id.id, self.adapter or '', self._nc_environment()

    def _nc_is_bound(self):
        self.ensure_one()
        return bool(self.nc_generation) or self.nc_link_state not in ('staged', 'approved')

    def _nc_listens(self):
        """Is what this connection sent, and what it receives, still read? The domain of it is LISTENING_DOMAIN."""
        self.ensure_one()
        return self.nc_link_state in LISTENING or self.nc_link_state == 'approved' and bool(self.nc_generation)

    def _nc_is_checked(self):
        """Did the provider confirm the account this connection speaks for NOW?"""
        self.ensure_one()
        return self.state == 'verified' and (self.nc_checked_account or '') == self._nc_account_key()

    def _nc_appointed(self):
        self.ensure_one()
        return bool(self.nc_appointment_reference and self.nc_appointment_date and self.nc_appointment_attachment_ids)

    def _nc_unverify(self):
        """The account of an unused connection changed: what was checked, and approved, was another one."""
        for record in self:
            vals = {'state': 'configured' if record.adapter else 'draft', 'nc_check': False, 'nc_check_error': False,
                    'nc_checked_account': False, 'nc_auto_activate': False}
            if record.nc_link_state == 'approved' and not record.nc_generation:
                vals.update(nc_link_state='staged', nc_approved_at=False, nc_approved_by=False)
            record.write(vals)

    def _nc_identity_lost(self):
        """Used, still needed, and no longer the account or the database its documents were sent from (for example the
        company's TIN was edited): nothing is sent or read through it until that is put right."""
        self.ensure_one()
        return self._nc_listens() and self._nc_is_bound() and (
            self.nc_foreign_database or (self.nc_bound_adapter, self.nc_bound_environment, self.nc_bound_account) != (
                self.adapter, self._nc_environment(), self._nc_account_key()))

    def _nc_policy_route(self, generation=None):
        """This record as configured NOW, for the comparison with what a document was bound to."""
        self.ensure_one()
        return policy.Route(
            self.env['ncollection.einvoice.route']._nc_tenant_key(), self.company_id.id,
            scope_of(self._nc_environment()), self.id, self.adapter or '', self._nc_account_key(),
            generation or self.nc_generation)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._nc_connection_guard(vals)
        records = super().create(vals_list)
        for record in records.sudo():
            if record.state == 'verified':
                record.nc_checked_account = record._nc_account_key()
            record._nc_keep_appointment(record._nc_note_event('prepared'))
        return records

    def write(self, vals):
        self._nc_connection_guard(vals)
        before = {record: record._nc_identity() for record in self}
        # a connection taken over from the earlier version has no appointment yet: it may be recorded once
        first = {record: not any(record[name] for name in APPOINTMENT_FIELDS) for record in self}
        approval = {'adapter', 'company_id'} | APPOINTMENT_FIELDS
        result = super().write(vals)
        if vals.get('state') == 'verified':
            for record in self:
                super(EInvoiceConnection, record.sudo()).write({'nc_checked_account': record._nc_account_key()})
        if 'nc_link_state' in vals:  # the engine's own step (the guard above lets nobody else write it)
            return result
        for record in self:
            if record._nc_identity() == before[record] and not approval & set(vals):
                continue
            if record._nc_is_bound():
                if record._nc_identity() == before[record]:
                    if not APPOINTMENT_FIELDS & set(vals):
                        continue
                    if first[record]:
                        record._nc_keep_appointment(record.sudo()._nc_note_event('appointed'))
                        continue
                raise UserError(self.env._(
                    "This connection is or was in use, so its company, provider, environment and appointment do not "
                    "change. Create another connection and switch to it."))
            if record._nc_identity() != before[record]:
                record.sudo()._nc_unverify()
            elif record.nc_link_state == 'approved':
                record.sudo().write({'nc_link_state': 'staged', 'nc_approved_at': False, 'nc_approved_by': False})
            record._nc_keep_appointment(record.sudo()._nc_note_event('changed'))
        return result

    def _nc_keep_appointment(self, event):
        """The evidence is unchangeable from the moment it is recorded, as part of the history of THIS connection."""
        self.ensure_one()
        files = self.sudo().nc_appointment_attachment_ids
        mine = files.filtered(lambda file: file.res_model == event._name
                              and event.browse(file.res_id).exists().provider_id == self)
        if files - mine:
            (files - mine).with_env(self.env).check_access('read')
            kept = mine | (files - mine)._nc_archive_copy(event)
            # past this model's own guard, which would treat the copy as another change
            # pylint: disable-next=super-method-mismatch
            super(EInvoiceConnection, self.sudo()).write({'nc_appointment_attachment_ids': [(6, 0, kept.ids)]})
        return True

    @api.ondelete(at_uninstall=False)
    def _nc_only_unused(self):
        for record in self:
            if record._nc_is_bound():
                raise UserError(self.env._("A connection that was in use is part of the record and is never deleted."))
            if record.nc_appointment_attachment_ids or 'approved' in record.sudo().nc_route_event_ids.mapped('action'):
                raise UserError(self.env._(
                    "This connection was approved, or has evidence of an appointment, so it is archived and never "
                    "deleted."))
        # its history says only that an unused draft was prepared, and goes with it
        self.env.cr.execute('DELETE FROM ncollection_einvoice_route_event WHERE provider_id IN %s',
                            (tuple(self.ids),))
        self.env['ncollection.einvoice.route.event'].invalidate_model()

    def _nc_connection_guard(self, vals):
        if self.env.su:
            return
        if CONNECTION_FIELDS & set(vals):
            raise UserError(self.env._("A connection is approved, used and replaced by its own actions."))
        if APPOINTMENT_FIELDS & set(vals) and not self.env.user.has_group(OPERATOR):
            raise AccessError(self.env._("Only an e-invoicing activation administrator records an appointment."))

    def _nc_note_event(self, action, detail=False, other=None):
        self.ensure_one()
        return self.env['ncollection.einvoice.route.event'].sudo().create({
            'provider_id': self.id, 'company_id': self.company_id.id, 'action': action,
            'environment': self.nc_bound_environment or self._nc_environment(), 'generation': self.nc_generation,
            'other_id': other and other.id, 'detail': detail and str(detail)[:500], 'actor_id': self.env.uid})

    # ------------------------------------------------------------------ figures for the screen
    @api.depends_context('uid')
    def _compute_nc_can_operate(self):
        self.nc_can_operate = self.env.user.has_group(OPERATOR)

    @api.depends('nc_generation', 'nc_link_state')
    def _compute_nc_appointment_locked(self):
        for record in self:  # the values as stored: what is being typed now does not lock itself
            stored = record._origin
            record.nc_appointment_locked = stored._nc_is_bound() and any(
                stored[name] for name in APPOINTMENT_FIELDS) if stored else False

    def _compute_nc_unsent_count(self):
        """What an administrator could take back: also what ended without ever being stored."""
        counts = dict(self.env['ncollection.einvoice.submission'].sudo()._read_group(
            [('provider_id', 'in', self.ids), ('state', 'in', OPEN_FLOW + ('dead',)), ('outcome_unknown', '=', False),
             ('einvoice_id.superseded_by_id', '=', False)], ['provider_id'], ['__count']))
        for record in self:
            record.nc_unsent_count = counts.get(record._origin, 0)

    def _compute_nc_foreign_database(self):
        Route = self.env['ncollection.einvoice.route']
        mine = Route._nc_tenant_key()
        routes = {route.active_id.id: route.tenant_key for route in Route.sudo().search(
            [('active_id', 'in', self.ids)])}
        for record in self:
            record.nc_foreign_database = record.id in routes and routes[record.id] != mine

    def _nc_open_figures(self, cr=None):
        """``{connection id: (to be sent, unknown, followed)}``."""
        cr = cr or self.env.cr
        found = dict.fromkeys(self.ids, (0, 0, 0))
        if self.ids:
            cr.execute("""
                SELECT s.provider_id,
                       count(*) FILTER (WHERE s.state IN %s AND NOT s.unknown),
                       count(*) FILTER (WHERE s.unknown),
                       count(*) FILTER (WHERE s.state = 'done' AND s.next_poll_at IS NOT NULL)
                  FROM (SELECT provider_id, state, next_poll_at,
                               state NOT IN ('done', 'rejected', 'withdrawn') AND (
                                   coalesce(outcome_unknown, false) OR EXISTS (
                                       SELECT 1 FROM ncollection_einvoice_submission_send i
                                        WHERE i.submission_id = b.id AND i.cleared_at IS NULL)) AS unknown
                          FROM ncollection_einvoice_submission b WHERE provider_id IN %s) s
                 GROUP BY s.provider_id""",
                       (OPEN_FLOW, tuple(self.ids)))
            found.update({row[0]: row[1:] for row in cr.fetchall()})
        return found

    def _compute_nc_counts(self):
        self.env['ncollection.einvoice.submission'].flush_model()
        self.env['ncollection.einvoice.submission.send'].flush_model()
        figures = self._nc_open_figures()
        for record in self:
            record.nc_pending_count, record.nc_unknown_count, record.nc_followed_count = figures.get(
                record.id, (0, 0, 0))

    @api.depends('nc_link_state', 'state', 'adapter', 'nc_live_key', 'nc_appointment_reference',
                 'nc_appointment_date', 'nc_appointment_attachment_ids')
    def _compute_nc_blockers(self):
        for record in self:
            problems = []
            if record.id and record.nc_link_state in ('staged', 'approved', 'retired', 'archived'):
                problems = record._nc_approval_problems()
            elif record.id and record.nc_link_state == 'draining':
                problems = record._nc_drain_problems()
            elif record.nc_link_state == 'active' and not record.nc_foreign_database and record._nc_identity_lost():
                problems = [self.env._("The account is not the one this connection was used with. Create another "
                                       "connection.")]
            elif record.nc_link_state == 'quarantined':
                problems = [record.nc_review_reason or '']
            record.nc_blockers = '\n'.join(problems) or False

    # ------------------------------------------------------------------ what stands in the way
    def _nc_approval_problems(self):
        """Before this connection may be put to use at all, as sentences."""
        self.ensure_one()
        record = self.sudo()
        problems = []
        if not record.adapter or not contract.find(record.adapter):
            return [self.env._("Choose an installed service provider.")]
        if not record._nc_is_checked():
            problems.append(self.env._("Check the connection first: the provider has not confirmed it."))
        if not record._nc_account_key():
            problems.append(self.env._("The company has no TIN, so the account cannot be tied to it."))
        elif record._nc_is_bound() and (record.nc_bound_adapter, record.nc_bound_environment,
                                        record.nc_bound_account) != (
                record.adapter, record._nc_environment(), record._nc_account_key()):
            problems.append(self.env._(
                "The account is not the one this connection was used with. Create another connection."))
        if record._nc_other_environment():
            problems.append(self.env._(
                "This company already exchanged e-invoices in the other environment. Use a separate "
                "workspace for sandbox tests."))
        # what was set aside may be at its provider too: its numbers are settled before anybody else sends
        for aside in self.sudo().search([('company_id', '=', record.company_id.id), ('id', '!=', record.id),
                                         ('nc_link_state', '=', 'quarantined')]):
            problems += ['%s: %s' % (aside.name, problem) for problem in aside._nc_drain_problems()]
        if scope_of(record._nc_environment()) == 'production':
            if not record._nc_appointed():
                problems.append(self.env._(
                    "Record the company's appointment of this provider: reference, date and evidence."))
            if not record.nc_live_ok:
                problems.append(self.env._("Confirm production for this company."))
        return problems

    def _nc_other_environment(self):
        """Did this company ever send or receive in the other kind of environment?"""
        self.ensure_one()
        self.env['ncollection.einvoice.submission'].flush_model()
        self.env['ncollection.einvoice.inbound'].flush_model()
        self.env.cr.execute("""
            SELECT DISTINCT environment FROM ncollection_einvoice_submission WHERE company_id = %s
             UNION SELECT DISTINCT environment FROM ncollection_einvoice_inbound WHERE company_id = %s""",
                            (self.company_id.id, self.company_id.id))
        mine = scope_of(self._nc_environment())
        return any(environment and scope_of(environment) != mine for (environment,) in self.env.cr.fetchall())

    def _nc_drain_problems(self):
        """What the connection in use must finish before another one may take over, as sentences."""
        self.ensure_one()
        pending, unknown, _followed = self._nc_outstanding()
        problems = []
        if unknown:
            problems.append(self.env._(
                "%s e-invoices whose outcome is unknown: the provider may hold them. Settle each one first.", unknown))
        if pending:
            problems.append(self.env._(
                "%s e-invoices still to be sent: wait, or take back the ones that never left.", pending))
        return problems

    def _nc_outstanding(self):
        """The figures as COMMITTED now, not as this transaction's snapshot remembers them; and never fewer than this
        transaction itself knows of."""
        self.ensure_one()
        self.env.flush_all()
        mine = self._nc_open_figures()[self.id]
        with self.env.registry.cursor() as cr:
            committed = self._nc_open_figures(cr)[self.id]
        return tuple(max(pair) for pair in zip(mine, committed))

    # ------------------------------------------------------------------ the actions
    def action_nc_approve(self):
        self._nc_require_operator()
        for record in self:
            if record.nc_link_state not in ('staged', 'retired', 'archived'):
                raise UserError(self.env._("This connection cannot be approved in its present status."))
            problems = record._nc_approval_problems()
            if problems:
                raise UserError('\n'.join(problems))
            record._nc_note_event('approved', detail=record.nc_appointment_reference)
            record.sudo().write({'nc_link_state': 'approved', 'nc_approved_at': fields.Datetime.now(),
                                 'nc_approved_by': self.env.uid})
        return True

    def action_nc_review_again(self):
        """The reason of a review may be gone (the module is back, the TIN is set): look once more."""
        self._nc_require_operator()
        Route = self.env['ncollection.einvoice.route'].sudo()
        for record in self.filtered(lambda rec: rec.nc_link_state == 'quarantined' and not rec.nc_generation).sudo():
            if not Route.search_count([('company_id', '=', record.company_id.id)], limit=1):
                record._nc_adopt_one()
                continue
            # another connection was put to use since: this one cannot simply go on where it was
            if record._nc_has_documents():
                raise UserError(self.env._(
                    "Another connection of this company was put to use since. Settle what is open here with the "
                    "provider's written statement, then archive it."))
            record.write({'nc_link_state': 'staged', 'nc_review_reason': False})
            record._nc_note_event('changed', detail='reviewed: it must be checked and approved like a new one')
        return True

    def _nc_has_documents(self):
        self.ensure_one()
        mine = [('provider_id', '=', self.id)]
        return bool(self.env['ncollection.einvoice.submission'].sudo().search_count(mine, limit=1)
                    or self.env['ncollection.einvoice.inbound'].sudo().search_count(mine, limit=1))

    def action_nc_confirm_database(self):
        """This database was renamed or copied, so its route is not trusted: confirm that THIS one speaks for the
        company. A new generation, so nothing queued before is sent by itself."""
        self.ensure_one()
        self._nc_require_operator()
        record, Route = self.sudo(), self.env['ncollection.einvoice.route'].sudo()
        route = Route.search([('active_id', '=', record.id)], limit=1)
        if record.nc_link_state != 'active' or not route or route.tenant_key == Route._nc_tenant_key():
            raise UserError(self.env._("Nothing to confirm: this database is the one the connection is used in."))
        route._nc_lock()
        problems = record._nc_approval_problems() + record._nc_drain_problems()
        if problems:
            raise UserError('\n'.join(problems))
        generation = route.generation + 1
        record.write({'nc_generation': generation})
        route.write({'generation': generation, 'tenant_key': Route._nc_tenant_key(),
                     'changed_at': fields.Datetime.now(), 'changed_by': self.env.uid})
        record._nc_note_event('activated', detail='database confirmed')
        return True

    def action_nc_activate(self):
        """Put an approved connection to use: the first of its company, or in the place of the drained one."""
        self.ensure_one()
        self._nc_require_operator()
        self._nc_activate()
        return True

    def _nc_current(self):
        """The connection this company sends through now."""
        return self.sudo().search([('company_id', '=', self.company_id.id), ('nc_link_state', 'in', OUTGOING)],
                                  limit=1)

    def _nc_activate(self):
        """The one place a route changes. The caller proved the right to do it."""
        self.ensure_one()
        record, Route = self.sudo(), self.env['ncollection.einvoice.route'].sudo()
        now, scope = fields.Datetime.now(), scope_of(record._nc_environment())
        self.env.cr.execute(
            'INSERT INTO ncollection_einvoice_route (company_id, environment, generation, create_uid, create_date, '
            "write_uid, write_date) VALUES (%s, %s, 0, %s, now() AT TIME ZONE 'UTC', %s, now() AT TIME ZONE 'UTC') "
            'ON CONFLICT DO NOTHING', (record.company_id.id, scope, self.env.uid, self.env.uid))
        # both environments of the company, in one order: two activations never wait for each other
        routes = Route.search([('company_id', '=', record.company_id.id)], order='environment')
        for route in routes:
            route._nc_lock()
        record.invalidate_recordset()
        route, current = routes.filtered(lambda row: row.environment == scope), record._nc_current()
        if current and current.nc_link_state != 'draining':
            raise UserError(self.env._(
                "%s is in use. Start the change of provider first, so that it finishes its work.", current.name))
        problems = record._nc_approval_problems() + (current._nc_drain_problems() if current else [])
        if problems:
            raise UserError('\n'.join(problems))
        generation = route.generation + 1
        try:
            same_scope = current if current and scope_of(current._nc_environment()) == scope else None
            policy.switch(
                same_scope and same_scope._nc_policy_route(), record._nc_policy_route(generation),
                last_generation=route.generation, verified=record.state == 'verified',
                approved=record.nc_link_state == 'approved',
                outstanding=sum(current._nc_outstanding()[:2]) if current else 0,
                appointed=record._nc_appointed())
        except policy.Blocked as exc:
            raise UserError(self.env._("This connection cannot be put to use now (%s).", exc.code)) from None
        if current:
            # a sandbox that is replaced by production has no documents (they would block it), and must bring none
            # into the real books afterwards: it is not read any more
            ended = {'nc_link_state': 'retired'} if same_scope else {
                'nc_link_state': 'archived', 'nc_webhook_enabled': False}
            current.write(dict(ended, nc_ended_at=now, nc_replaced_by_id=record.id))
            current._nc_note_event('replaced', other=record)
        self.env.flush_all()  # the index sees the old connection leave before the new one enters
        record.write({
            'nc_link_state': 'active', 'nc_generation': generation, 'nc_bound_adapter': record.adapter,
            'nc_bound_environment': record._nc_environment(), 'nc_bound_account': record._nc_account_key(),
            'nc_activated_at': now, 'nc_activated_by': self.env.uid, 'nc_ended_at': False,
            'nc_replaced_by_id': False, 'nc_auto_activate': False})
        (routes - route).filtered('active_id').write({'active_id': False, 'changed_at': now,
                                                      'changed_by': self.env.uid})
        route.write({'active_id': record.id, 'generation': generation, 'tenant_key': Route._nc_tenant_key(),
                     'changed_at': now, 'changed_by': self.env.uid})
        # a manager's word that the provider can take a reference to a document of another one was about that provider
        confirmed = self.env['ncollection.einvoice'].sudo().search([
            ('company_id', '=', record.company_id.id), ('submission_state', '=', 'not_submitted'),
            ('foreign_original_confirmed_by', '!=', False)])
        if confirmed:
            confirmed.write({'foreign_original_confirmed_by': False})
        record._nc_intake(closed=False)
        record._nc_note_event('activated', other=current or None)
        self.env.flush_all()

    def _nc_intake(self, closed):
        """Accept new e-invoices of this company, or stop accepting them. A real UPDATE: it waits for a document that
        is being accepted at this moment and makes a later one look again."""
        self.env['ncollection.einvoice.config'].sudo().search(
            [('company_id', '=', self.company_id.id)]).write({'nc_intake_closed': closed})
        self.env.flush_all()

    def action_nc_drain(self):
        """Stop accepting new e-invoices; what is queued is still sent through this connection."""
        self.ensure_one()
        self._nc_require_operator()
        if self.nc_link_state != 'active':
            raise UserError(self.env._("Only the connection in use can be replaced."))
        self._nc_intake(closed=True)
        self.sudo().write({'nc_link_state': 'draining'})
        self._nc_note_event('drain')
        return True

    def action_nc_resume(self):
        self.ensure_one()
        self._nc_require_operator()
        if self.nc_link_state != 'draining':
            raise UserError(self.env._("No change of provider is under way."))
        self.sudo().write({'nc_link_state': 'active'})
        self._nc_intake(closed=False)
        self._nc_note_event('resumed')
        return True

    def action_nc_archive_connection(self):
        """End the regular checks of a replaced connection. Nothing of it is deleted."""
        self.ensure_one()
        self._nc_require_operator()
        if self.nc_link_state not in ('staged', 'approved', 'retired', 'quarantined'):
            raise UserError(self.env._("The connection in use cannot be archived. Replace it first."))
        pending, unknown, followed = self._nc_outstanding()
        if pending or unknown:
            raise UserError(self.env._(
                "This connection still has e-invoices whose outcome is not settled. Settle them first."))
        if followed and self.nc_link_state != 'quarantined':  # that one is not read any more anyway
            raise UserError(self.env._(
                "%s e-invoices sent through this connection still wait for an answer. Archive it when they are "
                "settled.", followed))
        self.sudo().write({'nc_link_state': 'archived', 'nc_webhook_enabled': False})
        self._nc_note_event('archived', detail=followed and '%d answers were still open' % followed)
        return True

    def action_nc_withdraw_unsent(self):
        """Take back what this connection was asked to send and never did, so that it can be submitted again, with the
        same number, UUID and XML, through the connection in use then. Never a document that may have left."""
        self.ensure_one()
        self._nc_require_operator()
        submissions = self.env['ncollection.einvoice.submission'].sudo().search(
            [('provider_id', '=', self.id), ('state', 'in', OPEN_FLOW + ('dead',)),
             ('einvoice_id.superseded_by_id', '=', False)])
        taken = submissions.filtered(lambda sub: sub._nc_withdraw())
        if taken:
            self._nc_note_event('withdrawn', detail='%d' % len(taken))
        kept = len(submissions) - len(taken)
        return {'type': 'ir.actions.client', 'tag': 'display_notification', 'params': {
            'type': 'warning' if kept else 'success', 'sticky': bool(kept),
            'message': self.env._("%(taken)s e-invoices taken back. %(kept)s stay: they may have left, or are being "
                                  "sent.", taken=len(taken), kept=kept),
            'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}

    def action_nc_switch_open(self):
        self.ensure_one()
        self._nc_require_operator()
        return {'type': 'ir.actions.act_window', 'name': self.env._("Change of service provider"),
                'res_model': 'ncollection.einvoice.switch.wizard', 'view_mode': 'form', 'target': 'new',
                'context': {'default_candidate_id': self.id}}

    # ------------------------------------------------------------------ what the engine asks
    @api.model
    def _nc_outgoing(self, companies):
        """The connection each of ``companies`` sends through; none for a company without one."""
        return self.sudo().search([('company_id', 'in', companies.ids), ('nc_link_state', 'in', OUTGOING)])

    def _nc_binding(self):
        """What a submission keeps of the route it is queued for."""
        self.ensure_one()
        self.invalidate_recordset(['nc_foreign_database'], flush=False)  # asked now, never remembered
        if self.nc_foreign_database:
            raise UserError(self.env._(
                "This database was renamed or copied, so it sends nothing until an e-invoicing activation "
                "administrator confirms it on the service provider."))
        if self.nc_bound_account != self._nc_account_key():
            raise UserError(self.env._(
                "The account is not the one this connection was used with. Create another connection."))
        return {'route_generation': self.nc_generation, 'account_key': self.nc_bound_account,
                'tenant_key': self.env['ncollection.einvoice.route']._nc_tenant_key()}

    def _nc_capabilities(self):
        adapter = contract.find(self.adapter)
        return adapter.CAPABILITIES if adapter else frozenset()

    def _nc_require_capability(self, request):
        """A document kind the provider was never shown to take is refused here, before anything is queued."""
        self.ensure_one()
        needed = {'submit_credit_note' if request.document_kind == 'credit_note' else 'submit_invoice'}
        if request.self_billed:
            needed.add('submit_self_billed')
        if needed - self._nc_capabilities():
            raise UserError(self.env._(
                "%s is not known to accept this kind of document, so nothing was sent.", self.name))

    # ------------------------------------------------------------------ the connection check, for any adapter
    def action_nc_check(self):
        """Ask the provider who we are. In a job: a web request never waits on a provider."""
        if not self.env.user.has_group(MANAGER):
            raise AccessError(self.env._("Only an e-invoicing manager can check the connection."))
        self.check_access('write')
        self._nc_enqueue_check()
        return True

    def _nc_enqueue_check(self):
        """An adapter module with a richer check of its own extends this."""
        for record in self.filtered('adapter').sudo():
            record.write({'nc_check': 'queued', 'nc_check_error': False})
            self.env['ncollection.einvoice.health']._nc_release(record)
            record.with_company(record.company_id).with_delay(
                channel=CHANNEL, priority=1, description='Check an e-invoicing connection',
                identity_key='nc-einv-check-%s' % record.id)._nc_job_check()

    def _nc_job_check(self):
        self.ensure_one()
        record, now = self.sudo(), fields.Datetime.now()
        Health = self.env['ncollection.einvoice.health']
        if not record.adapter or record.nc_link_state in ('archived', 'quarantined'):
            return 'not in use'
        try:
            participant = self.env['ncollection.einvoice']._nc_adapter(record).check_connection()
        except (contract.AdapterError, UserError) as exc:
            # category, code and our own sentence: never a credential or a provider's text
            record.write({'nc_check': 'failed', 'nc_checked_at': now, 'nc_check_error': str(exc)[:300],
                          'state': 'configured'})
            if isinstance(exc, contract.AdapterError):
                Health._nc_note(record, exc)
            return 'failed'
        record.write({'nc_check': 'ok', 'nc_checked_at': now, 'nc_check_error': False, 'state': 'verified',
                      'asp_participant_id': participant or False})
        Health._nc_note(record)
        record._nc_check_passed()
        return 'ok'

    def _nc_check_passed(self):
        """Called by the check of an adapter when the provider confirmed the account."""
        self.ensure_one()
        record = self.sudo()
        if not (record.nc_auto_activate and record.nc_link_state == 'staged' and record._nc_is_test()):
            return
        current = record._nc_current()
        if current and not current._nc_is_test() or record._nc_approval_problems():
            return
        try:
            with self.env.cr.savepoint():
                if current.nc_link_state == 'active':
                    current._nc_intake(closed=True)
                    current.write({'nc_link_state': 'draining'})
                    current._nc_note_event('drain', detail='sandbox link of the platform')
                record.write({'nc_link_state': 'approved', 'nc_approved_at': fields.Datetime.now(),
                              'nc_approved_by': self.env.uid})
                record._nc_note_event('approved', detail='sandbox link of the platform')
                record._nc_activate()
        except UserError as exc:
            self.env.invalidate_all()
            record.write({'nc_check_error': str(exc)[:300]})

    # ------------------------------------------------------------------ taking over an earlier version's records
    @api.model
    def _nc_adopt_legacy(self):
        """Every provider record of the one-provider version becomes the connection in use it already was, where that
        is provable; anything else is set aside for a person. No network, no activation of anything that did not send
        before, idempotent. Returns the counts."""
        counts = dict.fromkeys(('active', 'staged', 'quarantined', 'submissions', 'unclaimed'), 0)
        Sub = self.env['ncollection.einvoice.submission'].sudo()
        Event = self.env['ncollection.einvoice.route.event'].sudo()
        done = set(Event.search([('action', 'in', ('migrated', 'quarantined'))]).provider_id.ids)
        already = Sub.search([('route_generation', '>', 0)])
        for record in self.sudo().with_context(active_test=False).search(
                [('nc_link_state', '=', 'staged'), ('nc_generation', '=', 0)], order='id'):
            if record.id in done or record.nc_route_event_ids:
                continue  # prepared under this version, or handled before
            counts[record._nc_adopt_one()] += 1
        for sub in Sub.search([('route_generation', '=', 0), ('provider_id.nc_generation', '>', 0)], order='id'):
            sub._nc_adopt()
        adopted = Sub.search([('route_generation', '>', 0)]) - already
        counts['submissions'], counts['unclaimed'] = len(adopted), len(
            adopted.filtered(lambda sub: not sub.fiscal_key))
        _logger.info('E-invoicing connections taken over: %s', counts)
        return counts

    def _nc_adopt_one(self):
        """One record of the earlier version: in use, prepared, or set aside. Returns which."""
        self.ensure_one()
        Route = self.env['ncollection.einvoice.route']
        subs = self.env['ncollection.einvoice.submission'].sudo().search([('provider_id', '=', self.id)])
        reason = self._nc_legacy_doubt(subs, self._nc_inbound_environments())
        if reason:
            self.write({'nc_link_state': 'quarantined', 'nc_review_reason': reason})
            self._nc_note_event('quarantined', detail=reason)
            for sub in subs:
                sub._nc_claim_number()  # its numbers are taken, whoever sends next
            return 'quarantined'
        if not self.adapter or not self._nc_account_key():
            self.write({'nc_link_state': 'staged', 'nc_review_reason': False})
            self._nc_note_event('migrated', detail='it was never usable: no provider or no TIN')
            return 'staged'
        if self.state != 'verified' and not self._nc_has_documents():
            self.write({'nc_link_state': 'staged', 'nc_review_reason': False})
            self._nc_note_event('migrated', detail='it was prepared, and neither confirmed nor used')
            return 'staged'
        if scope_of(self._nc_environment()) == 'production':
            # real documents need the company's appointment of the provider on record: production is confirmed again
            self.write({'nc_live_key': False, 'nc_live_confirmed_at': False, 'nc_live_confirmed_by': False})
        self.write({
            'nc_link_state': 'active', 'nc_generation': 1, 'nc_bound_adapter': self.adapter,
            'nc_bound_environment': self._nc_environment(), 'nc_bound_account': self._nc_account_key(),
            'nc_activated_at': self.create_date, 'nc_review_reason': False})
        Route.sudo().create({
            'company_id': self.company_id.id, 'environment': scope_of(self._nc_environment()), 'active_id': self.id,
            'generation': 1, 'tenant_key': Route._nc_tenant_key(), 'changed_at': self.create_date})
        self._nc_note_event('migrated', detail='%d submissions' % len(subs))
        for sub in subs.filtered(lambda row: not row.route_generation):
            sub._nc_adopt()
        return 'active'

    def _nc_legacy_doubt(self, subs, received):
        """Why this record cannot be proven to be the one connection its documents went through, or None."""
        self.ensure_one()
        now = self._nc_environment()
        seen = {environment for environment in subs.mapped('environment') if environment} | received
        if not self.adapter:
            return 'documents were exchanged but no provider is set' if subs or received else None
        if not contract.find(self.adapter):
            return 'the module of this provider is not installed'
        if seen - {now}:
            return 'documents were exchanged with another provider or environment'
        if subs.filtered(lambda sub: not sub.environment):
            return 'a document without a record of where it was sent'
        if subs.filtered(lambda sub: sub.company_id != self.company_id):
            return 'documents of another company'
        if (subs or received) and not self._nc_account_key():
            return 'the company has no TIN'
        return None


class EInvoiceConfigIntake(models.Model):
    _inherit = 'ncollection.einvoice.config'

    nc_intake_closed = fields.Boolean(string='Change of provider under way', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            if any('nc_intake_closed' in vals for vals in vals_list):
                raise UserError(self.env._("New e-invoices are stopped by the change of provider only."))
            context = {key: value for key, value in self.env.context.items() if key != 'default_nc_intake_closed'}
            self = self.with_env(self.env(context=context))
        return super().create(vals_list)

    def write(self, vals):
        if 'nc_intake_closed' in vals and not self.env.su:
            raise UserError(self.env._("New e-invoices are stopped by the change of provider only."))
        return super().write(vals)

    @api.model
    def _nc_hold_intake(self, company):
        """May a new e-invoice of ``company`` be accepted? Holds the answer until this transaction ends."""
        self.flush_model(['nc_intake_closed'])
        self.env.cr.execute('SELECT nc_intake_closed FROM ncollection_einvoice_config WHERE company_id = %s FOR SHARE',
                            (company.id,))
        row = self.env.cr.fetchone()
        if not row or row[0]:
            raise UserError(self.env._(
                "The service provider of %s is being changed, so no new e-invoice is accepted at the moment. Submit "
                "it when the change is done.", company.name))


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _nc_refuse_used_adapter(self):
        """An adapter whose connections were used stays: without it nobody could ask what became of a document."""
        names = set((self | self.downstream_dependencies(
            exclude_states=('uninstalled', 'uninstallable', 'to remove'))).mapped('name'))
        used = self.env['ncollection.einvoice.provider'].sudo().with_context(active_test=False).search(
            ['|', ('adapter', '!=', False), ('nc_bound_adapter', '!=', False)]).filtered(
            lambda record: record.nc_generation or record._nc_has_documents())
        for record in used:
            adapter = contract.find(record.nc_bound_adapter or record.adapter)
            if adapter and adapter.__module__.startswith('odoo.addons.') \
                    and adapter.__module__.split('.')[2] in names:
                raise UserError(self.env._(
                    "This module serves the e-invoicing connection %s, whose documents must stay traceable, so it "
                    "cannot be uninstalled.", record.name))

    def button_uninstall(self):
        self._nc_refuse_used_adapter()
        return super().button_uninstall()

    def module_uninstall(self):
        self._nc_refuse_used_adapter()
        return super().module_uninstall()
