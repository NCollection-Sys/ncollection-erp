# -*- coding: utf-8 -*-
"""The one approval workflow of every Construction document.

* ``state`` is written only by the server's own transitions (a superuser environment entered by the methods below),
  never by ``create`` / ``write`` of a user, whichever way the call arrives (form, import, RPC).
* A document that left draft is FROZEN: its own fields and its lines. A correction is a rejection, a new revision or
  a linked reversal, never a silent edit.
* The steps are data (``ncollection.construction.approval.rule``): document, order, group, threshold. Submitting
  starts at step one; a rejected document that comes back starts at step one again, and the log keeps every round.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

G = 'ncollection_construction.group_%s'

STATES = [('draft', 'Draft'), ('submitted', 'In review'), ('approved', 'Approved'), ('rejected', 'Rejected'),
          ('cancelled', 'Cancelled')]
EDITABLE = ('draft', 'rejected')


def without_defaults(context, names):
    """The context, less the default_<name> keys: nobody sets a server-kept field through a link."""
    return {key: value for key, value in context.items() if key not in {'default_%s' % name for name in names}}


class ConstructionLock(models.AbstractModel):
    _name = 'ncollection.construction.lock'
    _description = 'Row lock for Construction balances'

    lock_version = fields.Integer(readonly=True, copy=False, default=0)

    def _construction_lock(self):
        """Serialise everything that spends a balance of these rows.

        An UPDATE and not only a lock: two transactions that both spend must CONFLICT. The second one fails to
        serialise, Odoo runs it again, and it reads the balance the first one left. Ids in order, so two callers never
        wait for each other in a circle."""
        for record in self.sorted('id'):
            self.env.cr.execute(
                'UPDATE "%s" SET lock_version = COALESCE(lock_version, 0) + 1 WHERE id = %%s' % self._table,
                [record.id])
        self.env.invalidate_all(flush=True)


class ConstructionGuard(models.AbstractModel):
    """What the server decides, a user cannot send: a stored field declared readonly is refused in ``create`` and
    ``write``, whichever way the call arrives. Odoo itself enforces ``readonly`` in the form only. That covers a stored
    computed or related field too: an amount or a parent's state would otherwise be kept as it was sent."""
    _name = 'ncollection.construction.guard'
    _description = 'Server-decided fields'

    @api.model
    def _server_decided(self, vals):
        return [name for name in vals if name in self._fields and self._fields[name].store
                and self._fields[name].readonly
                and (name != 'company_id' or self._fields[name].related or self._fields[name].compute)
                and name not in models.MAGIC_COLUMNS
                and not name.startswith(('message_', 'activity_', 'website_message'))]

    @api.model
    def _guarded_links(self):
        return [name for name, field in self._fields.items() if field.type == 'many2one' and not field.readonly
                and field.comodel_name.startswith(('ncollection.construction.', 'account.move', 'project.'))]

    @api.model
    def _check_references(self, vals_list, defaults=False):
        """A document points only at what its author may read: the link itself would otherwise tell them about it.
        ``defaults``: the values Odoo fills in by itself count too, wherever they come from."""
        if self.env.su:
            return
        found = {}
        links = self._guarded_links()
        for vals in vals_list:
            if defaults:
                vals = {**self.default_get([name for name in links if name not in vals]), **vals}
            for name in links:
                value = vals.get(name)
                value = value.get('id') if isinstance(value, dict) else value
                if isinstance(value, models.BaseModel):
                    value = value.id
                if value and not isinstance(value, int):        # '12' would reach the same row unchecked
                    raise AccessError(self.env._("Your Construction role does not allow this."))
                if value:
                    found.setdefault(self._fields[name].comodel_name, set()).add(value)
        for model, ids in found.items():
            self.env[model].browse(sorted(ids)).check_access('read')

    @api.model
    def default_get(self, fields):
        """Odoo lets every user keep defaults of their own. What the server decides takes none of them."""
        values = super().default_get(fields)
        kept = self.env['ir.default']._get_model_defaults(self._name)
        for name in self._server_decided(values):
            if name in kept and 'default_%s' % name not in self.env.context:
                field = self._fields[name]
                values.pop(name)
                if field.default:
                    values[name] = field.convert_to_write(field.convert_to_cache(field.default(self), self), self)
        return values

    def onchange(self, values, field_names, fields_spec):
        """A form that is only being filled in computes figures of what it points at, so the same check applies."""
        def check(model, vals):
            model._check_references([vals])
            for name, commands in vals.items():
                field = model._fields.get(name)
                lines = self.env[field.comodel_name] if field is not None and field.type == 'one2many' else None
                if lines is not None and hasattr(lines, '_check_references'):
                    for command in commands or ():
                        if len(command) == 3 and isinstance(command[2], dict):
                            check(lines, command[2])
        saved = self.sudo()
        check(self, {name: value for name, value in values.items() if not (
            saved and self._fields.get(name) is not None and self._fields[name].type == 'many2one'
            and saved[name].id == value)})
        if not field_names:
            self._check_references([values], defaults=True)
        return super().onchange(values, field_names, fields_spec)

    # server-decided fields a model's own create() hands over through the context
    _own_defaults = frozenset()

    @api.model_create_multi
    def create(self, vals_list):
        # ``default_<field>`` in the context is a value too, and it may ride along into a server call
        sent = {k[8:]: v for k, v in self.env.context.items() if k.startswith('default_')}
        barred = set(self._server_decided(sent)) - self._own_defaults
        if barred:
            self = self.with_env(self.env(context=without_defaults(self.env.context, barred)))
        # a computed amount sent as 0 would be kept as 0: it is refused whatever its value
        if not self.env.su and any(self._fields[name].compute
                                   or vals[name] and vals[name] not in ('/', 'draft', 'open')
                                   for vals in vals_list for name in self._server_decided(vals)):
            raise AccessError(self.env._("The status changes only through its own buttons."))
        self._check_references(vals_list, defaults=True)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and self._server_decided(vals):
            raise AccessError(self.env._("The status changes only through its own buttons."))
        self._check_references([vals])
        result = super().write(vals)
        if not self.env.su and any(self._fields[n].type == 'many2one' for n in vals if n in self._fields):
            self.check_access('write')      # nobody moves a document to where they could not have made it
        return result


class ConstructionWorkflow(models.AbstractModel):
    _name = 'ncollection.construction.workflow'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'ncollection.construction.lock',
                'ncollection.construction.guard']
    _description = 'Construction document workflow'

    state = fields.Selection(STATES, default='draft', required=True, readonly=True, copy=False, tracking=True,
                             index=True)
    submitted_by_id = fields.Many2one('res.users', string='Submitted by', readonly=True, copy=False)
    approval_round = fields.Integer(readonly=True, copy=False, default=0)
    approval_step = fields.Integer(readonly=True, copy=False, default=0)
    approval_log_ids = fields.One2many(
        'ncollection.construction.approval.log', 'res_id', string='Approval history', readonly=True,
        domain=lambda self: [('res_model', '=', self._name)])
    next_approval = fields.Char(string='Waiting for', compute='_compute_next_approval')

    # fields a user may still write on a frozen document (chatter bookkeeping is always allowed)
    _workflow_open_fields = frozenset()

    @api.depends('state', 'approval_step')
    @api.depends_context('lang')
    def _compute_next_approval(self):
        for record in self:
            step = record._approval_steps()[record.approval_step:record.approval_step + 1] \
                if record.state == 'submitted' else False
            record.next_approval = step.name if step else (
                self.env._('Approver') if record.state == 'submitted' else False)

    # ------------------------------------------------------------------ what a document may answer for itself
    def _approval_amount(self):
        """The figure thresholds are compared with, in company currency."""
        return 0.0

    def _approval_project(self):
        return self.project_id if 'project_id' in self._fields else self.env['project.project']

    def _approval_contract(self):
        return self.contract_id if 'contract_id' in self._fields else self.env['ncollection.construction.contract']

    def _approval_company(self):
        return self.company_id

    def _check_ready(self):
        """Raise when the document is not complete enough to be reviewed."""

    def _before_approved(self):
        """Last checks and effects, under lock, in the transaction that approves."""

    def _after_approved(self):
        """Effects that need the document to be approved."""

    def _before_cancel(self):
        """Raise when cancelling would leave something behind."""

    # ------------------------------------------------------------------ guards
    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if not self.env.su:
            for record in records:
                if record.state != 'draft' or record.approval_step or record.submitted_by_id:
                    raise AccessError(self.env._("A document starts as a draft."))
        return records

    def write(self, vals):
        if not self.env.su:
            changed = {name for name in vals if name in self._fields}
            if changed & {'state', 'approval_step', 'approval_round', 'submitted_by_id', 'approval_log_ids',
                          'lock_version'}:
                raise AccessError(self.env._("The status changes only through its own buttons."))
            allowed = self._workflow_open_fields | {
                n for n in changed if n.startswith(('message_', 'activity_', 'website_message'))}
            if changed - allowed:
                self._require_editable()
            if changed - allowed - {'date', 'note'}:
                self._require_own_content()
        head = {'contract_id', 'project_id'} & set(vals) if 'line_ids' in self._fields else set()
        kept = {r.id: (r.line_ids.ids, [r[n].id for n in head]) for r in self} if head else {}
        result = super().write(vals)
        for record in self if head else ():
            lines, before = kept[record.id]
            if before != [record[n].id for n in head] and set(lines) & set(record.line_ids.ids):
                raise UserError(self.env._("Remove the lines first: they belong to the other project or contract."))
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(record.state not in ('draft', 'cancelled') or record.approval_round for record in self):
            raise UserError(self.env._("Only a draft that was never submitted can be deleted. Cancel it instead."))

    def _require_editable(self):
        for record in self:
            if record.state not in EDITABLE:
                raise UserError(self.env._(
                    "%s is no longer a draft, so it cannot be changed. Reject it or make a new revision.",
                    record.display_name))

    def _require_own_content(self):
        """A reversal says exactly the opposite of its original. Nobody edits it into something else."""
        if 'reversal_of_id' in self._fields and self.reversal_of_id:
            raise UserError(self.env._("A reversal mirrors its original, so it cannot be changed. Cancel it instead."))

    def _app_open(self, model):
        """The optional application behind ``model`` is installed, and this workspace may still use it: work done here
        with server rights must not revive an application the plan no longer has."""
        return model in self.env and model not in self.env['ir.ui.menu']._ncollection_blocked_models_cached()

    def _require_group(self, *names):
        """The caller holds one of the Construction groups named."""
        if not self.env.su and not any(self.env.user.has_group(G % name) for name in names):
            raise AccessError(self.env._("Your Construction role does not allow this."))

    # ------------------------------------------------------------------ transitions
    def _approval_steps(self):
        self.ensure_one()
        rules = self.env['ncollection.construction.approval.rule'].sudo().search([
            ('document', '=', self._name), ('company_id', 'in', [False, self._approval_company().id]),
            ('project_id', 'in', [False, self._approval_project().id])], order='sequence, id')
        # the most specific set wins as a whole: project, then company, then the shipped default
        for scope in (lambda r: r.project_id, lambda r: r.company_id and not r.project_id,
                      lambda r: not r.company_id and not r.project_id):
            chosen = rules.filtered(scope)
            if chosen:
                amount = abs(self._approval_amount())
                return chosen.filtered(lambda r: amount >= r.minimum_amount)
        return rules.browse()

    def _log(self, decision, step=False, note=False):
        self.env['ncollection.construction.approval.log'].sudo().create([{
            'res_model': self._name, 'res_id': record.id, 'round': record.approval_round, 'decision': decision,
            'step': step.name if step else False, 'user_id': self.env.user.id, 'note': note or False,
            'amount': record._approval_amount(), 'company_id': record._approval_company().id,
            'project_id': record._approval_project().id, 'contract_id': record._approval_contract().id}
            for record in self])

    def action_submit(self):
        for record in self:
            record.check_access('write')
            if record.state not in EDITABLE:
                raise UserError(self.env._("%s was already submitted.", record.display_name))
            record._check_ready()
            record.sudo().write({'state': 'submitted', 'submitted_by_id': self.env.user.id, 'approval_step': 0,
                                 'approval_round': record.approval_round + 1})
            record._log('submitted')
        return True

    def _check_may_approve(self, step):
        self.ensure_one()
        user = self.env.user
        if step:
            allowed = user in step.user_ids if step.user_ids else step.group_id in user.all_group_ids
        else:
            allowed = user.has_group(G % 'approver')
        if not allowed:
            raise AccessError(self.env._("This step is waiting for %s.",
                                         step.name if step else self.env._('Approver')))
        if self._approval_company().sudo().nc_construction_segregation:
            if user in (self.submitted_by_id, self.create_uid):
                raise AccessError(self.env._("Whoever prepared or submitted a document cannot approve it."))
            if self.sudo().approval_log_ids.filtered(
                    lambda log: log.round == self.approval_round and log.decision == 'approved'
                    and log.user_id == user):
                raise AccessError(self.env._("You already approved an earlier step of this document."))

    def action_approve(self):
        for record in self:
            record.check_access('read')
            record.sudo()._construction_lock()
            if record.state != 'submitted':
                raise UserError(self.env._("%s is not waiting for approval.", record.display_name))
            steps = record._approval_steps()
            step = steps[record.approval_step:record.approval_step + 1]
            record._check_may_approve(step)
            if record.approval_step + 1 < len(steps):
                record._log('approved', step)
                record.sudo().approval_step += 1
                continue
            record.sudo()._before_approved()
            record._log('approved', step)
            record.sudo().write({'state': 'approved', 'approval_step': 0})
            record.sudo()._after_approved()
        return True

    def action_reject(self, note=None):
        note = (note or self.env.context.get('reject_note') or '').strip()
        if not note:
            return {'type': 'ir.actions.act_window', 'res_model': 'ncollection.construction.reject.wizard',
                    'view_mode': 'form', 'target': 'new', 'name': self.env._('Reject'),
                    'context': {'default_res_model': self._name, 'default_res_ids': ','.join(map(str, self.ids))}}
        for record in self:
            if record.state != 'submitted':
                raise UserError(self.env._("%s is not waiting for approval.", record.display_name))
            step = record._approval_steps()[record.approval_step:record.approval_step + 1]
            record._check_may_approve(step)
            record._log('rejected', step, note)
            record.sudo().write({'state': 'rejected', 'approval_step': 0})
            record.sudo().message_post(body=self.env._("Rejected: %s", note))
        return True

    def action_cancel(self):
        for record in self:
            record.check_access('write')
            if record.state == 'cancelled':
                continue
            if record.state == 'approved':
                record._require_group('manager', 'accountant')
            record.sudo()._construction_lock()
            record.sudo()._before_cancel()
            record._log('cancelled')
            record.sudo().write({'state': 'cancelled', 'approval_step': 0})
        return True


class ConstructionLine(models.AbstractModel):
    """A line of a Construction document: company, project and freeze follow the document."""
    _name = 'ncollection.construction.line'
    _inherit = ['ncollection.construction.guard']
    _description = 'Construction document line'

    _document_field = None

    def _document(self):
        return self[self._document_field]

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if not self.env.su:
            lines._document()._require_editable()
            lines._document()._require_own_content()
        return lines

    def write(self, vals):
        if not self.env.su:
            self._document()._require_editable()
            self._document()._require_own_content()
        result = super().write(vals)
        if not self.env.su and self._document_field in vals:
            self._document()._require_editable()
            self._document()._require_own_content()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_only_editable(self):
        if not self.env.su:
            self._document()._require_editable()
            self._document()._require_own_content()


class ConstructionApprovalRule(models.Model):
    _name = 'ncollection.construction.approval.rule'
    _description = 'Construction approval step'
    _order = 'document, sequence, id'

    name = fields.Char(string='Step', required=True, translate=True)
    document = fields.Selection(selection='_selection_document', required=True)
    sequence = fields.Integer(default=10)
    group_id = fields.Many2one('res.groups', string='Approved by role', required=True, ondelete='restrict')
    user_ids = fields.Many2many('res.users', string='Only these users', help="Empty: anyone with the role.")
    minimum_amount = fields.Float(string='From amount', help="In company currency. 0: always.")
    company_id = fields.Many2one('res.company', help="Empty: the default of every company.")
    project_id = fields.Many2one('project.project', help="Steps of one project replace the company's as a whole.")
    active = fields.Boolean(default=True)

    @api.model
    def _selection_document(self):
        return [(name, self.env[name]._description) for name in sorted(self.env.registry)
                if 'approval_step' in self.env[name]._fields and not self.env[name]._abstract]

    @api.constrains('company_id', 'project_id')
    def _check_company(self):
        for rule in self:
            if rule.project_id and rule.project_id.company_id != rule.company_id:
                raise ValidationError(self.env._("The project belongs to another company."))

    def _check_shared(self):
        """The steps with no company bind every company: only somebody who has them all changes them."""
        if not self.env.su and any(not rule.company_id and not rule.project_id for rule in self) and \
                self.env['res.company'].sudo().search_count(
                    [('id', 'not in', self.env.user.company_ids.ids)], limit=1):
            raise AccessError(self.env._("These steps are shared by every company. Add your own company's steps."))

    @api.model_create_multi
    def create(self, vals_list):
        rules = super().create([self._with_company(vals) for vals in vals_list])
        rules._check_shared()
        return rules

    def write(self, vals):
        self._check_shared()
        result = super().write(self._with_company(vals))
        self._check_shared()
        if not self.env.su:
            self.check_access('write')
        return result

    @api.model
    def _with_company(self, vals):
        """The steps of a project belong to its company, whatever was left empty."""
        if not vals.get('project_id'):
            return vals
        project = self.env['project.project'].browse(vals['project_id'])
        project.check_access('read')
        given = {k: v for k, v in vals.items() if k != 'company_id' or v}
        return {'company_id': project.sudo().company_id.id, **given}

    @api.ondelete(at_uninstall=False)
    def _unlink_shared(self):
        self._check_shared()


class ConstructionApprovalLog(models.Model):
    _name = 'ncollection.construction.approval.log'
    _description = 'Construction approval history'
    _order = 'id'
    _log_access = True

    res_model = fields.Char(required=True, index=True, readonly=True)
    res_id = fields.Many2oneReference(model_field='res_model', required=True, index=True, readonly=True)
    round = fields.Integer(readonly=True)
    step = fields.Char(readonly=True)
    decision = fields.Selection([('submitted', 'Submitted'), ('approved', 'Approved'), ('rejected', 'Rejected'),
                                 ('cancelled', 'Cancelled')], required=True, readonly=True)
    user_id = fields.Many2one('res.users', string='By', required=True, readonly=True)
    note = fields.Text(readonly=True)
    amount = fields.Float(readonly=True, groups='ncollection_construction.group_price')
    company_id = fields.Many2one('res.company', readonly=True)
    project_id = fields.Many2one('project.project', readonly=True, ondelete='set null')
    contract_id = fields.Many2one('ncollection.construction.contract', readonly=True, index='btree_not_null',
                                  ondelete='set null')

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("The approval history cannot be changed."))
