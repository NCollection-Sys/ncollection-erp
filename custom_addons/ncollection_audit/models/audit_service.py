# -*- coding: utf-8 -*-
"""Audit Log 2.0: the read side (history list, event details, record timeline, version comparison).

Every method runs AS THE CALLING USER. What a user may see is decided in three layers, each enforced here or by the
ORM, never by the screen:

1. the ``auditlog`` ACL (``auditlog.group_auditlog_user``: Workspace Administrators and system administrators);
2. the COMPANY record rule on ``auditlog.log`` (security/audit_security.xml): an event of a company the user does not
   belong to is not returned, not counted, and not reachable by id;
3. the MODEL rule (``_nc_readable_model_ids``): an event about a document type the user cannot read in the ERP itself
   is not shown; and the FIELD rule (audit_values.masked): a restricted field's values are replaced by "Hidden".

Opening an event of a document that still exists also requires read access to THAT document (its own record rules).
"""
import logging
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models
from odoo.tools import SQL
from odoo.exceptions import AccessError, UserError
from odoo.tools.translate import LazyTranslate

from . import audit_values as V
from .auditlog_log import _doc_type_of

_logger = logging.getLogger(__name__)

_lt = LazyTranslate(__name__)

MAX_PAGE = 200
MAX_HISTORY = 1000
SORTS = {
    'date': 'create_date', 'user': 'user_id', 'document': 'name', 'type': 'model_model', 'action': 'nc_action',
    'company': 'nc_company_id',
}
ACTION_LABELS = {'create': _lt("Create"), 'update': _lt("Update"), 'delete': _lt("Delete"), 'other': _lt("Other")}


class AuditService(models.AbstractModel):
    _name = 'ncollection.audit.service'
    _description = 'Audit Log 2.0 service'

    # ---- access ----------------------------------------------------------

    @api.model
    def _nc_check_reader(self):
        if not self.env.user.has_group('auditlog.group_auditlog_user'):
            raise AccessError(self.env._("You are not allowed to read the Audit Log."))

    @api.model
    def _nc_readable_model_ids(self):
        """ir.model ids of the audited document types this user may read in the ERP itself."""
        self.env.cr.execute("SELECT DISTINCT model_id FROM auditlog_log WHERE model_id IS NOT NULL")
        ids = [row[0] for row in self.env.cr.fetchall()]
        result = []
        for model in self.env['ir.model'].sudo().browse(ids).exists():
            if model.model in self.env:
                if self.env[model.model].has_access('read'):
                    result.append(model.id)
            elif self.env.user.has_group('base.group_system'):
                result.append(model.id)          # a document type whose app was removed: administrators only
        return result

    @api.model
    def _nc_base_domain(self):
        # the copies of Invoice Amount Audit rows that the OCA rule wrote before 19.0.2.1.0 stay in the table (history
        # is never deleted) but are not shown: the screen reads that audit directly, and listing both was a duplicate
        return [('model_id', 'in', self._nc_readable_model_ids()), ('method', 'in', ('create', 'write', 'unlink')),
                ('model_model', 'not in', ('ncollection.invoice.audit', 'ncollection.invoice.header.audit'))]

    @api.model
    def _nc_log(self, log_id):
        """The event as this user may see it, or AccessError (never a hint that it exists)."""
        self._nc_check_reader()
        if not isinstance(log_id, int) or isinstance(log_id, bool):
            raise UserError(self.env._("Malformed request."))
        log = self.env['auditlog.log'].search(self._nc_base_domain() + [('id', '=', log_id)], limit=1)
        if not log:
            raise AccessError(self.env._("This audit event does not exist or you are not allowed to see it."))
        return log

    @api.model
    def _nc_document(self, log):
        """(record or None, readable). None when the document no longer exists (or its app was removed)."""
        if not log.model_model or log.model_model not in self.env or not log.res_id:
            return None, False
        record = self.env[log.model_model].with_context(active_test=False).browse(log.res_id)
        if not record.sudo().exists():
            return None, False
        return record, record.has_access('read')

    # ---- filters ---------------------------------------------------------

    @api.model
    def _nc_utc(self, value, end=False):
        if not value:
            return None
        try:
            day = fields.Date.to_date(value)
        except (ValueError, TypeError):
            raise UserError(self.env._("Malformed request.")) from None
        tz = pytz.timezone(self.env.user.tz or 'UTC')
        moment = datetime.combine(day + timedelta(days=1) if end else day, time.min)
        return tz.localize(moment).astimezone(pytz.utc).replace(tzinfo=None)

    @api.model
    def _nc_ids(self, values):
        if not values:
            return []
        if not isinstance(values, list) or len(values) > 500 or any(
                isinstance(v, bool) or not isinstance(v, int) for v in values):
            raise UserError(self.env._("Malformed request."))
        return values

    @api.model
    def _nc_domain(self, filters):
        filters = filters or {}
        if not isinstance(filters, dict):
            raise UserError(self.env._("Malformed request."))
        domain = self._nc_base_domain()
        start, stop = self._nc_utc(filters.get('date_from')), self._nc_utc(filters.get('date_to'), end=True)
        if start:
            domain.append(('create_date', '>=', start))
        if stop:
            domain.append(('create_date', '<', stop))
        if filters.get('user_ids'):
            domain.append(('user_id', 'in', self._nc_ids(filters['user_ids'])))
        actions = [a for a in (filters.get('actions') or []) if a in ACTION_LABELS]
        if actions:
            domain.append(('nc_action', 'in', actions))
        types = [t for t in (filters.get('doc_types') or []) if isinstance(t, str) and len(t) <= 128]
        if types:
            exact = [t for t in types if ':' in t]
            models_ = [t for t in types if ':' not in t]
            if exact and models_:
                domain += ['|', ('nc_doc_type', 'in', exact), ('model_model', 'in', models_)]
            elif exact:
                domain.append(('nc_doc_type', 'in', exact))
            else:
                domain.append(('model_model', 'in', models_))
        if filters.get('company_ids'):
            domain.append(('nc_company_id', 'in', self._nc_ids(filters['company_ids'])))
        reference = filters.get('reference')
        if isinstance(reference, str) and reference.strip():
            domain.append(('name', 'ilike', reference.strip()[:128]))
        record = filters.get('record')
        if isinstance(record, dict) and record.get('model') and record.get('res_id'):
            if not isinstance(record['res_id'], int) or isinstance(record['res_id'], bool):
                raise UserError(self.env._("Malformed request."))
            domain += [('model_model', '=', str(record['model'])[:128]), ('res_id', '=', record['res_id'])]
        elif isinstance(filters.get('res_id'), int) and not isinstance(filters.get('res_id'), bool):
            domain.append(('res_id', '=', filters['res_id']))
        text = filters.get('search')
        if isinstance(text, str) and text.strip():
            # Requirement 15: one box searches the WHOLE accessible history on the server (the base domain above keeps
            # it to what this user may read, so neither rows nor the count reach another company): document
            # number / reference, document type, the original description, the partner, the user, the changed
            # field and its old / new value. Paged and counted by the database, never in the browser.
            text = text.strip()[:128]
            # fields restricted to a group: read as superuser (the reader may not read field metadata), used only to
            # EXCLUDE their values from the match
            restricted = self.env['ir.model.fields'].sudo().search([('groups', '!=', False)]).ids or [0]
            domain += ['|', '|', '|', '|', '|', '|', '|', '|',
                       ('name', 'ilike', text), ('model_name', 'ilike', text), ('nc_doc_type', 'ilike', text),
                       ('nc_doc_description', 'ilike', text), ('nc_partner_name', 'ilike', text),
                       ('user_id.name', 'ilike', text), ('line_ids.field_description', 'ilike', text),
                       # values only of fields every reader may see (a group-restricted field shows "Hidden" in
                       # the event, so a search on its value would confirm a guess)
                       ('line_ids', 'any', [('old_value_text', 'ilike', text), ('field_id', 'not in', restricted)]),
                       ('line_ids', 'any', [('new_value_text', 'ilike', text), ('field_id', 'not in', restricted)])]
        reversed_ = filters.get('reversed')
        undone = self.env['ncollection.audit.undo'].sudo().search(
            [('original_log_ref', '!=', 0), ('kind', '!=', 'version')]).mapped('original_log_ref')
        if reversed_ == 'reversed':
            domain.append(('id', 'in', undone))
        elif reversed_ == 'not_reversed':
            domain.append(('id', 'not in', undone))
        elif reversed_ == 'undo_events':
            domain.append(('nc_undo_id', '!=', False))
        return domain

    # ---- rows ------------------------------------------------------------

    @api.model
    def _nc_description(self, log, label):
        name = V.doc_name(self.env, log.name, log.model_model, log.res_id, label)
        if log.nc_action == 'create':
            text = self.env._("Created %(type)s %(name)s", type=label, name=name)
        elif log.nc_action == 'delete':
            text = self.env._("Deleted %(type)s %(name)s", type=label, name=name)
        else:
            labels = [V.label(self.env, log.model_model, line.field_name, line.field_description)
                      for line in log.line_ids[:3]]
            more = len(log.line_ids) - len(labels)
            text = self.env._("Changed %(fields)s", fields=', '.join(labels)) if labels else self.env._("Updated")
            if more > 0:
                text += ' ' + self.env._("(+%(count)s more)", count=more)
        if log.nc_undo_id and log.nc_undo_id.sudo().kind == 'version':
            text = self.env._("Restore to the version of event #%(id)s: %(text)s", id=log.nc_undo_id.original_log_ref,
                              text=text)
        elif log.nc_undo_id:
            text = self.env._("Undo of event #%(id)s: %(text)s", id=log.nc_undo_id.original_log_ref, text=text)
        return text

    @api.model
    def _nc_changes(self, log, label):
        """Requirement 15: WHAT changed, in words ('Status: Draft → Posted; Amount: 1,000.00 → 1,200.00'), apart from
        the document's own description. Values are shown as the event screen shows them (restricted ones masked)."""
        if log.nc_action == 'create':
            text = self.env._("Document created")
        elif log.nc_action == 'delete':
            text = self.env._("Record deleted")
        else:
            parts = ['%s: %s → %s' % (row['label'], row['before'] or '—', row['after'] or '—')
                     for row in self._nc_lines(log, None)]
            text = '; '.join(parts) or self.env._("Updated")
        if log.nc_undo_id and log.nc_undo_id.sudo().kind == 'version':
            text = self.env._("Restore to the version of event #%(id)s: %(text)s", id=log.nc_undo_id.original_log_ref,
                              text=text)
        elif log.nc_undo_id:
            text = self.env._("Undo of event #%(id)s: %(text)s", id=log.nc_undo_id.original_log_ref, text=text)
        return text

    @api.model
    def _nc_row(self, log, undone):
        label = V.doc_label(self.env, log.nc_doc_type or log.model_model, log.model_name)
        lines = self._nc_lines(log, None) if log.nc_action == 'update' else []
        readable = False
        if log.model_model in self.env and log.res_id:
            record = self.env[log.model_model].browse(log.res_id)
            readable = bool(record.exists()) and record.has_access('read')
        return {
            'id': log.id,
            'date': fields.Datetime.to_string(log.create_date),
            'user': log.user_id.sudo().name or log.nc_actor_login or '',
            'user_id': log.user_id.id,
            'document': V.doc_name(self.env, log.name, log.model_model, log.res_id, label),
            'model': log.model_model or '',
            'res_id': log.res_id,
            'type': label,
            'description': self._nc_description(log, label),
            # the document's own text only to a reader of that document (record rules), as the event screen
            'doc_description': (log.nc_doc_description or '') if readable else '',
            'changes_text': self._nc_changes(log, label),
            'before': '; '.join('%s: %s' % (r['label'], r['before'] or '—') for r in lines),
            'after': '; '.join('%s: %s' % (r['label'], r['after'] or '—') for r in lines),
            'partner': (log.nc_partner_name or '') if readable else '',
            'action': log.nc_action or 'other',
            'company': log.nc_company_id.sudo().name or '',
            'changes': len(log.line_ids),
            'reversed': log.id in undone,
            'undo_event': bool(log.nc_undo_id),
        }

    @api.model
    def nc_audit_search(self, filters=None, offset=0, limit=50, sort='date', direction='desc'):
        """One page of the history. Newest first unless the caller asks otherwise; the id is always the tie-breaker,
        so two events in the same second keep a stable order across pages."""
        self._nc_check_reader()
        if (isinstance(offset, bool) or not isinstance(offset, int) or offset < 0 or isinstance(limit, bool)
                or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE):
            raise UserError(self.env._("Malformed request."))
        column = SORTS.get(sort, 'create_date')
        way = 'asc' if direction == 'asc' else 'desc'
        domain = self._nc_domain(filters)
        Log = self.env['auditlog.log']
        total = Log.search_count(domain)
        logs = Log.search(domain, offset=offset, limit=limit, order='%s %s, id %s' % (column, way, way))
        undone = set(self.env['ncollection.audit.undo'].sudo().search(
            [('original_log_ref', 'in', logs.ids), ('kind', '!=', 'version')]).mapped('original_log_ref'))
        return {'total': total, 'rows': [self._nc_row(log, undone) for log in logs]}

    @api.model
    def nc_audit_options(self):
        """What the filters can offer: only users, document types and companies that occur in events THIS user may
        see (deactivated users included - they still did what they did)."""
        self._nc_check_reader()
        domain = self._nc_base_domain()
        Log = self.env['auditlog.log']
        users = Log._read_group(domain, ['user_id'], ['__count'])
        types = Log._read_group(domain, ['nc_doc_type', 'model_model', 'model_name'], ['__count'])
        companies = Log._read_group(domain + [('nc_company_id', '!=', False)], ['nc_company_id'], ['__count'])
        seen, doc_types = set(), []
        for key, model, model_name, _count in types:
            value = key or model
            if not value or value in seen:
                continue
            seen.add(value)
            doc_types.append({'key': value, 'label': V.doc_label(self.env, value, model_name)})
        doc_types.sort(key=lambda item: item['label'].lower())
        return {
            'users': sorted(({'id': u.id, 'name': u.sudo().name, 'active': u.sudo().active}
                             for u, _c in users if u), key=lambda item: (item['name'] or '').lower()),
            'doc_types': doc_types,
            'companies': [{'id': c.id, 'name': c.sudo().name} for c, _c in companies if c],
            'actions': [{'key': k, 'label': self.env._(v)} for k, v in ACTION_LABELS.items() if k != 'other'],
            'can_undo': self.env.user.has_group('ncollection_audit.group_audit_undo'),
            'multi_company': len(self.env.user.company_ids) > 1,
        }

    # ---- one event -------------------------------------------------------

    @api.model
    def _nc_lines(self, log, record):
        model = self.env[log.model_model] if log.model_model in self.env else None
        currency = V.currency_of(record.sudo()) if record is not None else (
            log.nc_company_id.sudo().currency_id or self.env.company.currency_id)
        rows = []
        for line in log.line_ids.sorted(lambda ln: (ln.field_description or ln.field_name or '').lower()):
            field = model._fields.get(line.field_name) if model is not None else None
            label = V.label(self.env, log.model_model, line.field_name, line.field_description)
            if field is None:
                # a field that no longer exists: its restriction cannot be checked, so only administrators see it,
                # and a credential by name never
                hidden = (not self.env.user.has_group('base.group_system')
                          or V.SECRET_NAME.search(line.field_name or ''))
                text = self.env._("Hidden (restricted field)")
                rows.append({'field': line.field_name, 'label': label,
                             'before': text if hidden else (line.old_value_text or ''),
                             'after': text if hidden else (line.new_value_text or ''),
                             'before_kind': 'masked' if hidden else 'value',
                             'after_kind': 'masked' if hidden else 'value', 'type': 'unknown'})
                continue
            before, before_kind = V.display(self.env, log.model_model, field, line.old_value, line.old_value_text,
                                            currency)
            after, after_kind = V.display(self.env, log.model_model, field, line.new_value, line.new_value_text,
                                          currency)
            rows.append({'field': field.name, 'label': label, 'before': before, 'after': after,
                         'before_kind': before_kind, 'after_kind': after_kind, 'type': field.type})
        return rows

    @api.model
    def nc_audit_event(self, log_id):
        log = self._nc_log(log_id)
        record, readable = self._nc_document(log)
        if record is not None and not readable:
            raise AccessError(self.env._("You are not allowed to see this document's history."))
        undo = self.env['ncollection.audit.undo'].sudo().search(
            [('original_log_ref', '=', log.id), ('kind', '!=', 'version')], limit=1)
        label = V.doc_label(self.env, log.nc_doc_type or log.model_model, log.model_name)
        technical = self.env.user.has_group('base.group_system')
        can_undo = self.env.user.has_group('ncollection_audit.group_audit_undo')
        undo_check = {}
        if can_undo:
            try:
                with self.env.cr.savepoint():
                    undo_check = self.env['ncollection.audit.undo']._nc_analyse(log)
            except (UserError, AccessError) as error:
                undo_check = {'available': False, 'reason': str(error)}
            except Exception:  # noqa: BLE001 - the event must still open; the failure is logged, never hidden
                _logger.exception("Audit Log: the Undo check of event %s failed", log.id)
                undo_check = {'available': False, 'reason': self.env._(
                    "The Undo check failed for this event; the failure was logged for the administrator.")}
        return {
            **self._nc_row(log, {log.id} if undo else set()),
            'lines': self._nc_lines(log, record),
            'exists': record is not None,
            'type': label,
            'request': (log.http_request_id.sudo().name or '') if technical else '',
            'session': (log.http_session_id.sudo().display_name or '') if technical else '',
            'ip': (log.nc_remote_addr or '') if technical else '',
            'technical_model': log.model_model if technical else '',
            'source': dict(log._fields['nc_source']._description_selection(self.env)).get(log.nc_source, ''),
            'undone_by': {'id': undo.id, 'user': undo.user_id.name, 'date': fields.Datetime.to_string(
                undo.create_date), 'log_ids': undo.result_log_ids.ids} if undo else False,
            'undo_of': {'id': log.nc_undo_id.original_log_ref} if log.nc_undo_id else False,
            'can_undo': can_undo,
            # said BEFORE the user opens the Undo tab: available, or the exact reason it is not (a pure read)
            'undo_available': bool(undo_check.get('available')),
            'undo_reason': undo_check.get('reason') or '',
            # where this event's Record History and Compare Versions live: an invoice line's are its invoice's
            'history_model': log.nc_master_model or log.nc_parent_model or log.model_model,
            'history_res_id': log.nc_master_res_id or log.nc_parent_res_id or log.res_id,
        }

    # ---- record history & versions ---------------------------------------

    @api.model
    def _nc_history_logs(self, model, res_id):
        """The visible events of one document AND of its children (an invoice's line events), oldest first."""
        self._nc_check_reader()
        if (not isinstance(model, str) or len(model) > 128 or isinstance(res_id, bool)
                or not isinstance(res_id, int)):
            raise UserError(self.env._("Malformed request."))
        if model in self.env:
            record = self.env[model].with_context(active_test=False).browse(res_id)
            if record.sudo().exists() and not record.has_access('read'):
                raise AccessError(self.env._("You are not allowed to see this document's history."))
        logs = self.env['auditlog.log'].search(
            self._nc_base_domain() + ['|', '&', ('nc_master_model', '=', model), ('nc_master_res_id', '=', res_id),
                                      '|', '&', ('model_model', '=', model), ('res_id', '=', res_id),
                                      '&', ('nc_parent_model', '=', model), ('nc_parent_res_id', '=', res_id)],
            order='create_date asc, id asc', limit=MAX_HISTORY)
        # Within ONE save the master document's own event comes first: an invoice's lines are created inside the
        # invoice's own create, so their rows have lower ids, but the invoice exists first.
        return logs.sorted(lambda log: (log.create_date, 0 if (log.model_model, log.res_id) == (model, res_id) else 1,
                                        log.id))

    @api.model
    def _nc_save_key(self, log):
        """R12: the SAVE an event belongs to - its transaction time AND its HTTP request (not the timestamp alone: two
        users saving in the same second are two saves). Outside a request (cron, import) the transaction alone."""
        return (log.create_date, log.http_request_id.id or 0)

    @api.model
    def _nc_operation_end(self, logs, index):
        """The last event of the same save as ``logs[index]``: a version is everything one save recorded (the
        document, its lines, a payment's journal entry)."""
        key = self._nc_save_key(logs[index])
        while index + 1 < len(logs) and self._nc_save_key(logs[index + 1]) == key:
            index += 1
        return index

    @api.model
    def _nc_saves(self, logs):
        """[(start, end)] index ranges of the saves of ``logs`` (already in history order)."""
        saves, index = [], 0
        while index < len(logs):
            end = self._nc_operation_end(logs, index)
            saves.append((index, end))
            index = end + 1
        return saves

    @api.model
    def _nc_master_identity(self, model, res_id, own):
        """(name, type label) of a master document. Its own latest event when it has one; otherwise (a model whose
        header is not audited, e.g. an invoice whose LINES carry every event - OCA auditlog cannot audit
        account.move itself, #431) the master record as it is now, never the name of one of its lines."""
        if own:
            label = V.doc_label(self.env, own.nc_doc_type or model)
            return V.doc_name(self.env, own.name, model, res_id, label), label
        record = self.env[model].sudo().browse(res_id).exists() if model in self.env else False
        if not record:
            return False, V.doc_label(self.env, model)
        if not record.with_env(self.env).has_access('read'):
            # never the identity of a document the reader may not open (record rules, other companies)
            return '#%s' % res_id, V.doc_label(self.env, model)
        label = V.doc_label(self.env, _doc_type_of(record))
        return V.doc_name(self.env, record.display_name, model, res_id, label), label

    @api.model
    def nc_audit_documents(self, filters=None, offset=0, limit=50):
        """R12: the document-centric list - ONE row per master document that has visible events matching the
        filters, newest activity first: its latest event, how many saves (versions) and events it has."""
        self._nc_check_reader()
        if (isinstance(offset, bool) or not isinstance(offset, int) or offset < 0 or isinstance(limit, bool)
                or not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE):
            raise UserError(self.env._("Malformed request."))
        domain = self._nc_domain(filters) + [('nc_master_model', '!=', False)]
        Log = self.env['auditlog.log']
        groups = Log._read_group(domain, ['nc_master_model', 'nc_master_res_id'],
                                 ['id:max', '__count'])
        groups.sort(key=lambda g: g[2], reverse=True)          # the newest event id = the latest activity
        page = groups[offset:offset + limit]
        latest = Log.browse([g[2] for g in page])
        # versions counted EXACTLY as the history counts them: distinct saves = (transaction time, HTTP request)
        saves = {}
        if page:
            query = Log._search(domain + [('nc_master_res_id', 'in', [g[1] for g in page])])
            self.env.cr.execute(SQL(
                "SELECT auditlog_log.nc_master_model, auditlog_log.nc_master_res_id, COUNT(DISTINCT "
                "(auditlog_log.create_date, COALESCE(auditlog_log.http_request_id, 0)))"
                " FROM %s WHERE %s GROUP BY 1, 2",
                query.from_clause, query.where_clause or SQL("TRUE")))
            saves = {(model, res_id): count for model, res_id, count in self.env.cr.fetchall()}
        undone = set(self.env['ncollection.audit.undo'].sudo().search(
            [('original_log_ref', 'in', latest.ids), ('kind', '!=', 'version')]).mapped('original_log_ref'))
        rows = []
        for (model, res_id, _last_id, count), log in zip(page, latest):
            row = self._nc_row(log, undone)
            own = Log.search(self._nc_base_domain() + [('model_model', '=', model), ('res_id', '=', res_id)],
                             order='create_date desc, id desc', limit=1)
            name, label = self._nc_master_identity(model, res_id, own)
            row.update({'master_model': model, 'master_res_id': res_id, 'events': count,
                        'versions': saves.get((model, res_id), 0),
                        'type': label, 'document': name or row['document']})
            rows.append(row)
        return {'total': len(groups), 'rows': rows}

    @api.model
    def _nc_amount_rows(self, model, res_id):
        """The Invoice Amount Audit rows of an invoice, oldest first (that audit is the AUTHORITY for amounts: they are
        read here, never copied). Callers have already checked the reader may see this invoice's history."""
        if model != 'account.move' or 'ncollection.invoice.audit' not in self.env:
            return self.env['auditlog.log'].browse()
        domain = [('res_id', '=', res_id)]
        invoice = self.env['account.move'].browse(res_id)
        if invoice.sudo().exists():
            if not invoice.has_access('read'):          # defensive: never amounts of an invoice the reader can't open
                return self.env['ncollection.invoice.audit'].browse()
        else:
            # a DELETED invoice has no record rule left to apply: its amounts are shown only within the companies the
            # reader works in (the amount audit keeps the invoice's company)
            domain.append(('company_id', 'in', self.env.companies.ids))
        return self.env['ncollection.invoice.audit'].sudo().search(domain, order='create_date asc, id asc')

    @api.model
    def _nc_amount_entry(self, row):
        currency = row.currency_id or self.env.company.currency_id
        money = lambda value: V.formatLang(self.env, value, currency_obj=currency)  # noqa: E731
        return {
            'id': row.id, 'date': fields.Datetime.to_string(row.logged_at),
            'user': row.user_id.sudo().name or row.user_login or '',
            'tx': fields.Datetime.to_string(row.create_date),        # the transaction time, for ordering
            'event': dict(row._fields['event']._description_selection(self.env)).get(row.event, row.event),
            'untaxed': [money(row.old_amount_untaxed), money(row.new_amount_untaxed)],
            'tax': [money(row.old_amount_tax), money(row.new_amount_tax)],
            'total': [money(row.old_amount_total), money(row.new_amount_total)],
        }

    @api.model
    def _nc_header_entries(self, model, res_id):
        """R12: the Invoice HEADER audit of an invoice (customer, dates, terms, reference, journal, currency...: what
        OCA auditlog cannot record on account.move, #431), one entry per save, oldest first. The same reader check as
        the amounts: never the header of an invoice the reader cannot open, a deleted one only within their
        companies."""
        Header = 'ncollection.invoice.header.audit'
        if model != 'account.move' or Header not in self.env:
            return []
        domain = [('res_id', '=', res_id)]
        invoice = self.env['account.move'].browse(res_id)
        if invoice.sudo().exists():
            if not invoice.has_access('read'):
                return []
        else:
            domain.append(('company_id', 'in', self.env.companies.ids))
        entries = []
        for row in self.env[Header].sudo().search(domain, order='create_date asc, id asc'):
            # QA-C: one entry per save AND origin - what the user typed apart from what Odoo filled while posting
            key = (row.create_date, row.logged_at, row.user_id.id, row.origin or '')
            if not entries or entries[-1]['_key'] != key:
                origin = row.origin or ''
                entries.append({'_key': key, 'id': row.id, 'date': fields.Datetime.to_string(row.logged_at),
                                'tx': fields.Datetime.to_string(row.create_date), 'origin': origin,
                                'origin_label': dict(row._fields['origin']._description_selection(self.env)).get(
                                    origin, ''),
                                'user': row.user_id.sudo().name or row.user_login or '', 'changes': []})
            field = self.env['account.move']._fields.get(row.field_name)
            label = field.get_description(self.env, ['string'])['string'] if field else ''   # the READER's language
            entries[-1]['changes'].append({'label': label or row.field_label or row.field_name,
                                           'old': row.old_value or '', 'new': row.new_value or ''})
        for entry in entries:
            entry.pop('_key')
        return entries

    @api.model
    def nc_audit_history(self, model, res_id):
        logs = self._nc_history_logs(model, res_id)
        undone = set(self.env['ncollection.audit.undo'].sudo().search(
            [('original_log_ref', 'in', logs.ids), ('kind', '!=', 'version')]).mapped('original_log_ref'))
        own = logs.filtered(lambda log: log.model_model == model and log.res_id == res_id)
        first = own[:1]
        exists = model in self.env and bool(self.env[model].sudo().browse(res_id).exists())
        versions = []
        for number, (start, end) in enumerate(self._nc_saves(logs), start=1):
            group = logs[start:end + 1]
            head = group[0]
            row = self._nc_row(head, undone)
            row['version'] = number
            row['events'] = len(group)
            row['log_ids'] = group.ids
            fields_seen = []
            for log in group:
                for line in log.line_ids:
                    name = V.label(self.env, log.model_model, line.field_name, line.field_description)
                    if name not in fields_seen:
                        fields_seen.append(name)
            row['fields'] = fields_seen
            row['child'] = (head.model_model, head.res_id) != (model, res_id)
            row['reversed'] = any(log.id in undone for log in group)
            if len(group) > 1:
                row['description'] = self.env._("%(first)s (+%(more)s related changes in the same save)",
                                                first=row['description'], more=len(group) - 1)
            versions.append(row)
        return {
            'model': model, 'res_id': res_id, 'exists': exists,
            'document': self._nc_master_identity(model, res_id, own[-1:])[0] or first.name or '#%s' % res_id,
            'type': self._nc_master_identity(model, res_id, own[-1:])[1],
            'complete': bool(first) and first.nc_action == 'create',
            'truncated': len(logs) >= MAX_HISTORY,
            'versions': versions,
            # the Invoice Amount Audit, shown in the same timeline (its own timestamps: the application clock at the
            # moment of the change; audit events carry their transaction's start time)
            'amounts': [self._nc_amount_entry(row) for row in self._nc_amount_rows(model, res_id)],
            # R12: the invoice header changes (customer, dates, terms, reference...), from the Invoice Header Audit
            'headers': self._nc_header_entries(model, res_id),
        }

    @api.model
    def _nc_state_after(self, events, index, key, first_action):
        """The value of ``key`` = (model, record id, field) right after event ``index`` (0-based), as
        (raw, raw_text, known).

        Exact from what was recorded: the last event at or before ``index`` that recorded it gives its NEW value (a
        deletion: the record is gone, so it is empty); failing that, the first LATER event that recorded it gives its
        OLD value (the value it had all along). Recorded by neither: empty when that record's history starts with its
        creation (a creation states every non-empty value, and before it the record did not exist), else unknown."""
        for log, lines in reversed(events[:index + 1]):
            line = lines.get(key)
            if line is not None:
                if log.nc_action == 'delete':
                    return None, None, True
                return line.new_value, line.new_value_text, True
        for log, lines in events[index + 1:]:
            if (log.model_model, log.res_id) == key[:2] and log.nc_action == 'create':
                # the record is created AFTER this version: at this version it did not exist (empty)
                return None, None, True
            line = lines.get(key)
            if line is not None and log.nc_action != 'create':
                return line.old_value, line.old_value_text, True
        if first_action.get(key[:2]) == 'create':
            return None, None, True
        return None, None, False

    @api.model
    def _nc_amount_at(self, amounts, cutoff, name):
        """An invoice amount as the Invoice Amount Audit recorded it at the end of a version: the NEW value of the
        last row before ``cutoff`` (the start of the next recorded event), else the OLD value of the first row."""
        # Matched on the TRANSACTION time, not the wall clock: an amount row's own create_date is the start of the
        # database transaction that wrote it - the same clock as an audit event's create_date, so a row belongs exactly
        # to the operation that changed the amount. (logged_at, kept and shown as recorded, has whole seconds only and
        # could not tell two quick operations apart.) Nothing historical is rewritten.
        before = amounts.filtered(lambda row: cutoff is None or row.create_date < cutoff)
        if before:
            return before[-1]['new_' + name], True
        if amounts:
            return amounts[0]['old_' + name], True
        return None, False

    @api.model
    def nc_audit_compare(self, model, res_id, log_a, log_b):
        """Version A vs version B of one document (its own fields, its lines, and for an invoice its amounts from the
        Invoice Amount Audit), from recorded history only (never guessed)."""
        logs = self._nc_history_logs(model, res_id)
        ids = logs.ids
        if log_a not in ids or log_b not in ids:
            raise AccessError(self.env._("These versions are not part of this document's visible history."))
        ia, ib = sorted((ids.index(log_a), ids.index(log_b)))

        sa, sb = self._nc_operation_end(logs, ia), self._nc_operation_end(logs, ib)
        events = [(log, {(log.model_model, log.res_id, line.field_name): line for line in log.line_ids})
                  for log in logs]
        keys, first_action, line_names = [], {}, {}
        for log, lines in events:
            first_action.setdefault((log.model_model, log.res_id), log.nc_action)
            if (log.model_model, log.res_id) != (model, res_id):
                line_names[(log.model_model, log.res_id)] = V.doc_name(
                    self.env, log.name, log.model_model, log.res_id)
            for key in lines:
                if key not in keys:
                    keys.append(key)
        Model = self.env[model] if model in self.env else None
        record = Model.with_context(active_test=False).browse(res_id).sudo().exists() if Model is not None else None
        currency = V.currency_of(record) if record else self.env.company.currency_id
        gaps, rows = [], []

        def status_of(field, ra, rb, ka, kb, kind_a, kind_b):
            if not ka or not kb:
                return 'unknown'
            if kind_a == 'empty' and kind_b != 'empty':
                return 'added'
            if kind_a != 'empty' and kind_b == 'empty':
                return 'removed'
            try:
                return 'unchanged' if V.same(field, V.parse(field, ra), V.parse(field, rb)) else 'changed'
            except (ValueError, SyntaxError):
                return 'unchanged' if (ra or '') == (rb or '') else 'changed'

        for key in keys:
            key_model, key_id, name = key
            owner = self.env[key_model] if key_model in self.env else None
            field = owner._fields.get(name) if owner is not None else None
            if field is None:
                continue
            ra, ta, ka = self._nc_state_after(events, sa, key, first_action)
            rb, tb, kb = self._nc_state_after(events, sb, key, first_action)
            da, kind_a = V.display(self.env, key_model, field, ra, ta, currency) if ka else (
                self.env._("Not recorded"), 'unknown')
            db, kind_b = V.display(self.env, key_model, field, rb, tb, currency) if kb else (
                self.env._("Not recorded"), 'unknown')
            label = V.label(self.env, key_model, name, field.string)
            line = line_names.get((key_model, key_id))
            if line:
                label = self.env._("Line %(line)s · %(field)s", line=line, field=label)
            own_field = (key_model, key_id) == (model, res_id)
            rows.append({'field': name if own_field else '%s:%s:%s' % key, 'label': label, 'a': da, 'b': db,
                         'status': status_of(field, ra, rb, ka, kb, kind_a, kind_b),
                         'a_kind': kind_a, 'b_kind': kind_b, 'line': bool(line)})
        # AMOUNTS from the Invoice Amount Audit (the authority), at the end of each version
        amounts = self._nc_amount_rows(model, res_id)
        if amounts:
            def next_moment(index):
                # the start of the NEXT operation (events of the same transaction share one time and one state)
                later = [log.create_date for log in logs[index + 1:] if log.create_date > logs[index].create_date]
                return later[0] if later else None

            cut_a = next_moment(ia)
            cut_b = next_moment(ib)
            amount_field = self.env['ncollection.invoice.audit']._fields['new_amount_total']
            for name, label in (('amount_untaxed', self.env._("Untaxed Amount")),
                                ('amount_tax', self.env._("Tax Amount")),
                                ('amount_total', self.env._("Total Amount"))):
                va, ka = self._nc_amount_at(amounts, cut_a, name)
                vb, kb = self._nc_amount_at(amounts, cut_b, name)
                (da, kind_a), (db, kind_b) = (
                    (V.formatLang(self.env, value, currency_obj=amounts[-1].currency_id or currency), 'value') if known
                    else (self.env._("Not recorded"), 'unknown')
                    for value, known in ((va, ka), (vb, kb)))
                status = 'unknown' if not (ka and kb) else (
                    'unchanged' if V.same(amount_field, va, vb) else 'changed')
                rows.append({'field': name, 'label': label, 'a': da, 'b': db, 'status': status,
                             'a_kind': kind_a, 'b_kind': kind_b, 'amount': True})
        # GAP DETECTION: an event whose recorded OLD value is not the previous event's NEW value means something
        # changed the field without being recorded (auditing switched off, a raw SQL write, a legacy period).
        last = {}
        for log, lines in events:
            for key, line in lines.items():
                owner = self.env[key[0]] if key[0] in self.env else None
                field = owner._fields.get(key[2]) if owner is not None else None
                if field is None:
                    continue
                if key in last and log.nc_action == 'update':
                    try:
                        if not V.same(field, V.parse(field, last[key]), V.parse(field, line.old_value)):
                            gaps.append({'field': V.label(self.env, key[0], key[2], field.string), 'event': log.id})
                    except (ValueError, SyntaxError):
                        # a value that cannot be read back is not evidence of a gap either way
                        _logger.debug("audit compare: unreadable value of %s on event %s", key, log.id)
                last[key] = line.new_value if log.nc_action != 'delete' else line.old_value
        order = {'changed': 0, 'added': 1, 'removed': 2, 'unknown': 3, 'unchanged': 4}
        rows.sort(key=lambda r: (0 if r.get('amount') else 1, order[r['status']], r.get('line', False),
                                 (r['label'] or '').lower()))
        own_first = first_action.get((model, res_id))
        return {
            'a': {'id': logs[ia].id, 'version': ia + 1, 'date': fields.Datetime.to_string(logs[ia].create_date),
                  'action': logs[ia].nc_action, 'user': logs[ia].user_id.sudo().name or logs[ia].nc_actor_login or ''},
            'b': {'id': logs[ib].id, 'version': ib + 1, 'date': fields.Datetime.to_string(logs[ib].create_date),
                  'action': logs[ib].nc_action, 'user': logs[ib].user_id.sudo().name or logs[ib].nc_actor_login or ''},
            'rows': rows,
            'summary': {status: sum(1 for r in rows if r['status'] == status)
                        for status in ('changed', 'added', 'removed', 'unchanged', 'unknown')},
            'complete': own_first == 'create',
            'gaps': gaps,
        }

    # ---- navigation ------------------------------------------------------

    @api.model
    def nc_audit_open_document(self, log_id):
        """An action opening the document of an event, only when it exists and the user may read it."""
        log = self._nc_log(log_id)
        record, readable = self._nc_document(log)
        if log.nc_parent_model and log.nc_parent_model in self.env:
            record = self.env[log.nc_parent_model].browse(log.nc_parent_res_id)       # a line opens its invoice
            readable = bool(record.sudo().exists()) and record.has_access('read')
            record = record if readable else None
        if record is None or not readable:
            raise UserError(self.env._("This document no longer exists or you cannot open it."))
        return {'type': 'ir.actions.act_window', 'res_model': record._name, 'res_id': record.id,
                'views': [(False, 'form')], 'target': 'current'}

    @api.model
    def action_open_history(self, model, res_ids):
        """The contextual "Audit History" action (bound to the audited document types)."""
        self._nc_check_reader()
        res_id = res_ids[0] if res_ids else 0
        return {
            'type': 'ir.actions.client', 'tag': 'ncollection_audit.audit_center',
            'name': self.env._("Audit History"),
            'context': {'nc_audit_record': {'model': model, 'res_id': res_id}},
        }
