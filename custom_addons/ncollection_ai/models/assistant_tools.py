# -*- coding: utf-8 -*-
"""What the assistant can do, each as ONE tool run with the rights of the person asking (never sudo).

Reading tools answer at once. Writing tools do NOT write: they check the values and return a PROPOSAL the person sees
as a card (field, old value, new value); only their own click runs it (``assistant.py``). There is no setting that
skips the card, no delete tool and no tool that sends anything: an e-mail opens as a draft in the ordinary composer.
"""
import ast
import json
import logging

from lxml import etree

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import html2plaintext

from . import ai_topics
from .ai_question import _ALLOWED_GROUPS

_logger = logging.getLogger(__name__)

# Technical records: settings, rights, keys, mail servers, logs. The person may be allowed to see some of them, the
# assistant has no business there.
_DENIED_PREFIXES = ('ir.', 'base.', 'res.groups', 'res.config', 'res.users.', 'bus.', 'auth', 'fetchmail.', 'payment.',
                    'ncollection.ai', 'ncollection.einvoice', 'ncollection.role', 'ncollection.admin', 'mail.mail',
                    'mail.message', 'mail.notification', 'iap.', 'web_', 'report.', 'queue.job', 'mail.guest')
_READ_ONLY_MODELS = ('res.users', 'res.company', 'res.currency', 'account.move.line', 'account.payment',
                     'account.bank.statement.line', 'mail.activity.type', 'stock.quant', 'stock.move.line')
_IDENTITY_MODELS = ('res.partner', 'res.users', 'hr.employee', 'crm.lead', 'mailing.contact', 'res.company')
_MAX_ROWS = 80
_MAX_WRITE = 50
_MAX_TEXT = 400
_NUMBERS = ('integer', 'float', 'monetary')
_SIMPLE = ('char', 'text', 'html', 'integer', 'float', 'monetary', 'boolean', 'date', 'datetime', 'selection',
           'many2one', 'many2many', 'one2many')


def _schema(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required)}


_DOMAIN = {'type': 'array', 'items': {}, 'description': "Odoo search domain, e.g. [[\"state\",\"=\",\"posted\"]]. "
                                                        "Dates are YYYY-MM-DD. Use [] for everything."}
_MODEL = {'type': 'string', 'description': "Technical model name, e.g. account.move"}
_NAMES = {'type': 'array', 'items': {'type': 'string'}}
# name -> (skill, description, input schema)
TOOLS = {
    'find_models': ('search', "Find which kinds of records exist here. Returns technical model names and labels.",
                    _schema({'text': {'type': 'string', 'description': "A word such as invoice, task, product"}},
                            ['text'])),
    'describe_model': ('search', "List the fields of a model: name, label, type, options. Call it before searching or "
                                 "writing a model you have not described yet.", _schema({'model': _MODEL}, ['model'])),
    'search_records': ('search', "Read records. Returns at most 80 rows and the total count.",
                       _schema({'model': _MODEL, 'domain': _DOMAIN, 'fields': _NAMES,
                                'order': {'type': 'string'}, 'limit': {'type': 'integer'}}, ['model', 'fields'])),
    'group_records': ('search', "Totals per group. Prefer it to adding up rows. aggregates look like "
                                "amount_total:sum, __count, date:max; groupby like partner_id, date:month.",
                      _schema({'model': _MODEL, 'domain': _DOMAIN, 'groupby': _NAMES, 'aggregates': _NAMES,
                               'order': {'type': 'string'}, 'limit': {'type': 'integer'}},
                              ['model', 'groupby', 'aggregates'])),
    'open_view': ('open', "Show records on the person's screen as a list, kanban, pivot or graph, already filtered "
                          "and grouped. Use it when they ask to see or open something.",
                  _schema({'model': _MODEL, 'title': {'type': 'string'}, 'domain': _DOMAIN, 'groupby': _NAMES,
                           'view': {'type': 'string', 'enum': ['list', 'kanban', 'pivot', 'graph', 'calendar']},
                           'measure': {'type': 'string', 'description': "Number field for pivot and graph"},
                           'graph_type': {'type': 'string', 'enum': ['bar', 'line', 'pie']}},
                          ['model', 'title', 'view'])),
    'open_record': ('open', "Open one record on the person's screen.",
                    _schema({'model': _MODEL, 'id': {'type': 'integer'}}, ['model', 'id'])),
    'find_screens': ('open', "Find screens in this person's own menus, with the path to reach each. Use it for "
                             "'where is' and 'how do I' questions. Empty text lists the applications.",
                     _schema({'text': {'type': 'string', 'description': "One or two words, in the person's language "
                                                                        "or English"}}, ['text'])),
    'open_screen': ('open', "Open a screen that find_screens returned.",
                    _schema({'menu': {'type': 'integer'}}, ['menu'])),
    'describe_screen': ('open', "The buttons, tabs and required fields of a record's form as this person sees them. "
                                "Read it before explaining how to do something.",
                        _schema({'model': _MODEL}, ['model'])),
    'read_documents': ('search', "Read the files attached to a record (PDF, Excel, text).",
                       _schema({'model': _MODEL, 'id': {'type': 'integer'}}, ['model', 'id'])),
    'read_discussion': ('search', "Read the latest messages and notes in the history of a record.",
                        _schema({'model': _MODEL, 'id': {'type': 'integer'}}, ['model', 'id'])),
    'business_overview': ('report', "Ready figures of this company: invoicing per month, receivables, top customers "
                                    "and what the question mentions.",
                          _schema({'question': {'type': 'string'}}, ['question'])),
    'accounting_report': ('report', "Run a financial report and read its lines. Set open to show it on the screen.",
                          _schema({'report': {'type': 'string', 'enum': []},
                                   'date_from': {'type': 'string'}, 'date_to': {'type': 'string'},
                                   'open': {'type': 'boolean'}}, ['report', 'date_from', 'date_to'])),
    'accounting_checks': ('report', "Audit a period: draft entries, invoices without tax, possible duplicate bills, "
                                    "suppliers without a tax number, bank lines not matched, overdue invoices.",
                          _schema({'date_from': {'type': 'string'}, 'date_to': {'type': 'string'}},
                                  ['date_from', 'date_to'])),
    'create_record': ('write', "Propose a new record. The person confirms it on a card before anything is saved. "
                               "values: field name to value; a many2one takes an id or an exact name; lines take a "
                               "list of objects.",
                      _schema({'model': _MODEL, 'values': {'type': 'object'},
                               'attach_files': {'type': 'boolean', 'description': "Also attach the files the person "
                                                                                  "just sent, e.g. the scanned bill"},
                               'reason': {'type': 'string', 'description': "One short sentence for the card"}},
                              ['model', 'values'])),
    'update_records': ('write', "Propose changes to existing records (at most 50). The person confirms them on a card "
                                "before anything is saved.",
                       _schema({'model': _MODEL, 'ids': {'type': 'array', 'items': {'type': 'integer'}},
                                'values': {'type': 'object'}, 'reason': {'type': 'string'}},
                               ['model', 'ids', 'values'])),
    'draft_email': ('draft', "Open the e-mail composer with a draft about a record. The person reads it and sends it.",
                    _schema({'model': _MODEL, 'id': {'type': 'integer'}, 'subject': {'type': 'string'},
                             'body': {'type': 'string', 'description': "Plain text, blank line between paragraphs"}},
                            ['model', 'id', 'subject', 'body'])),
}


class AiTools(models.AbstractModel):
    _name = 'ncollection.ai.tools'
    _description = 'AI assistant tools (run as the asking user)'

    # ------------------------------------------------------------ registry
    @api.model
    def _definitions(self, skills):
        """The tools offered to the model, for the skills of the agent and what this person may use."""
        out = []
        for name, (skill, description, schema) in TOOLS.items():
            if skill not in skills or not self._offered(name):
                continue
            if name == 'accounting_report':
                schema = json.loads(json.dumps(schema))
                schema['properties']['report']['enum'] = sorted(self._reports())
            out.append({'name': name, 'description': description, 'input_schema': schema})
        return out

    def _offered(self, name):
        if name == 'business_overview':
            return any(self.env.user.has_group(g) for g in _ALLOWED_GROUPS)
        if name == 'accounting_report':
            return bool(self._reports())
        if name == 'accounting_checks':
            return 'account.move' in self.env and self.env.user.has_group('account.group_account_readonly')
        return True

    @api.model
    def _run(self, name, args):
        """{'result': data} or {'proposal': ...}, with an optional 'action' for the screen, a 'label' for the steps."""
        if name not in TOOLS or not self._offered(name):
            raise UserError(self.env._("Unknown request."))
        return getattr(self, '_tool_%s' % name)(**{
            key: value for key, value in args.items() if key in TOOLS[name][2]['properties']})

    # ------------------------------------------------------------ guards
    def _kind(self, name, operation='read'):
        Model = self.env.get(name) if isinstance(name, str) else None
        if Model is None or Model._abstract or Model._transient or name.startswith(_DENIED_PREFIXES):
            raise UserError(self.env._("There are no such records: %s", str(name)[:80]))
        if operation != 'read' and name in _READ_ONLY_MODELS:
            raise UserError(self.env._("The assistant does not change records of this kind."))
        Model.check_access(operation)
        return Model

    def _readable(self, Model):
        """Fields this person may read, without files, keys and technical plumbing."""
        secret = self.env['ncollection.ai.pii']._is_secret
        got = Model.fields_get(attributes=['string', 'type', 'selection', 'relation', 'required', 'readonly', 'help',
                                           'store', 'searchable', 'groupable'])
        if Model._name == 'res.users':
            got = {k: v for k, v in got.items() if k in ('id', 'name', 'display_name', 'active')}
        return {name: info for name, info in got.items()
                if info['type'] in _SIMPLE and not secret(name)
                and not name.startswith(('message_', 'activity_', '__'))}

    def _domain(self, Model, domain):
        """A clean domain whose every field is one the person may read."""
        if isinstance(domain, str):
            try:
                domain = ast.literal_eval(domain or '[]')
            except (ValueError, SyntaxError):
                raise UserError(self.env._("The search filter is not readable.")) from None
        if not isinstance(domain, (list, tuple)) or len(domain) > 40:
            raise UserError(self.env._("The search filter is not readable."))
        clean = []
        for leaf in domain:
            if leaf in ('&', '|', '!'):
                clean.append(leaf)
                continue
            if not isinstance(leaf, (list, tuple)) or len(leaf) != 3 or not isinstance(leaf[0], str) \
                    or not isinstance(leaf[1], str) or leaf[1] in ('any', 'not any', 'any!', 'not any!'):
                raise UserError(self.env._("The search filter is not readable."))
            self._path(Model, leaf[0])
            clean.append((leaf[0], leaf[1], leaf[2]))
        try:
            return list(Domain(clean))
        except (ValueError, AssertionError, TypeError, IndexError):
            raise UserError(self.env._("The search filter is not readable.")) from None

    def _path(self, Model, path):
        """Every step of a dotted field path is readable on its own model."""
        for part in path.split(':')[0].split('.'):
            if Model is None:
                raise UserError(self.env._("Unknown field: %s", path[:80]))
            known = self._readable(Model)
            if part not in known and part != 'id':
                raise UserError(self.env._("Unknown field: %s", path[:80]))
            relation = known.get(part, {}).get('relation')
            Model = self._kind(relation) if relation else None

    # ------------------------------------------------------------ reading
    def _tool_find_models(self, text=''):
        words = [w for w in str(text)[:80].split() if len(w) > 1][:5]
        domain = Domain.OR([Domain(name, 'ilike', w) for w in words for name in ('name', 'model')]) if words else []
        rows = []
        # sudo: names of record types only; each one is kept only where the person may read it.
        for model in self.env['ir.model'].sudo().search(domain, limit=200):
            Model = self.env.get(model.model)
            if Model is None or Model._abstract or Model._transient or model.model.startswith(_DENIED_PREFIXES) \
                    or not Model.has_access('read'):
                continue
            rows.append({'model': model.model, 'label': model.name})
        return {'result': rows[:30], 'label': self.env._("Looked for the right records")}

    def _tool_describe_model(self, model):
        Model = self._kind(model)
        rows = []
        for name, info in self._readable(Model).items():
            row = {'field': name, 'label': info['string'], 'type': info['type']}
            if info.get('selection'):
                row['options'] = [s[0] for s in info['selection']][:30]
            if info.get('relation'):
                row['to'] = info['relation']
            if info.get('required'):
                row['required'] = True
            if info.get('readonly'):
                row['readonly'] = True
            if not info.get('store'):
                row['computed'] = True
            rows.append(row)
        return {'result': rows[:220], 'label': self.env._("Read the fields of %s", self._label(Model))}

    def _label(self, Model):
        return self.env['ir.model']._get(Model._name).name

    # pylint: disable-next=redefined-outer-name
    def _tool_search_records(self, model, fields, domain=None, order=None, limit=40):
        Model = self._kind(model)
        known = self._readable(Model)
        names = [n for n in (fields or []) if n in known][:25] or ['display_name']
        domain = self._domain(Model, domain or [])
        limit = min(max(int(limit or 40), 1), _MAX_ROWS)
        records = Model.search(domain, order=self._sorting(Model, order), limit=limit)
        return {'result': {'total': Model.search_count(domain, limit=100000),
                           'rows': [self._row(r, names, known) for r in records]},
                'label': self.env._("Searched %s", self._label(Model))}

    def _sorting(self, Model, order):
        if not order:
            return None
        for part in str(order).split(','):
            bits = part.split()
            if not bits or len(bits) > 2 or bits[0].split(':')[0] not in self._readable(Model) \
                    or (len(bits) == 2 and bits[1].lower() not in ('asc', 'desc')):
                raise UserError(self.env._("Unknown field: %s", part[:80]))
        return str(order)

    def _remember(self, *names):
        """Names of people and companies shown to the model: the conversation keeps them, so they are pseudonymised
        also where they come back inside a sentence."""
        seen = self.env.context.get('nc_ai_names')
        if seen is not None:
            seen.update(n for n in names if n)

    def _title(self, record):
        if record._name in _IDENTITY_MODELS:
            self._remember(record.display_name, record['name'] if 'name' in record._fields else None)
        return record.display_name

    def _row(self, record, names, known):
        row = {'id': record.id}
        for name in names:
            value, kind = record[name], known[name]['type']
            if kind == 'many2one':
                row[name] = self._title(value) if value else None
                if value:
                    row[name + '.id'] = value.id
            elif kind in ('one2many', 'many2many'):
                row[name] = [self._title(r) for r in value[:10]]
            elif kind == 'html':
                row[name] = html2plaintext(value or '')[:_MAX_TEXT]
            elif isinstance(value, str):
                person = name in ('name', 'display_name', 'complete_name') and record._name in _IDENTITY_MODELS
                if person:
                    self._remember(value)
                # 'display_name' is an identity to the redaction; a document's own name is not one.
                row['partner_name' if person else 'label' if name == 'display_name' else name] = value[:_MAX_TEXT]
            else:
                row[name] = value if isinstance(value, (int, float, bool)) else str(value)
        return row

    def _tool_group_records(self, model, groupby, aggregates, domain=None, order=None, limit=60):
        Model = self._kind(model)
        for spec in groupby or []:
            self._path(Model, str(spec))
        known = self._readable(Model)
        for spec in [str(a) for a in aggregates or [] if a != '__count']:
            name, _sep, function = spec.partition(':')
            kinds = {'sum': _NUMBERS, 'avg': _NUMBERS, 'min': _NUMBERS + ('date', 'datetime'),
                     'max': _NUMBERS + ('date', 'datetime'), 'count_distinct': _SIMPLE}.get(function, ())
            if known.get(name, {}).get('type') not in kinds:
                raise UserError(self.env._("These records cannot be totalled that way."))
        domain = self._domain(Model, domain or [])
        aggregates = list(aggregates or [])[:6] or ['__count']
        groupby = list(groupby or [])[:3]
        if order and not all(p.split()[0] in groupby + aggregates for p in str(order).split(',') if p.split()):
            order = None
        try:
            groups = Model._read_group(domain, groupby, aggregates, order=order or None,
                                       limit=min(max(int(limit or 60), 1), _MAX_ROWS))
        except (ValueError, KeyError):
            raise UserError(self.env._("These records cannot be totalled that way.")) from None
        rows = []
        for group in groups:
            row = {}
            for spec, value in zip(groupby + aggregates, group):
                if isinstance(value, models.BaseModel):
                    row[spec] = self._title(value) if value else None
                    row[spec + '.id'] = value.id
                else:
                    row[spec] = value if isinstance(value, (int, float, bool, type(None))) else str(value)
            rows.append(row)
        return {'result': rows, 'label': self.env._("Added up %s", self._label(Model))}

    def _tool_read_documents(self, model, id):  # noqa: A002  pylint: disable=redefined-builtin
        record = self._record(model, id)
        files = self.env['ir.attachment'].search([
            ('res_model', '=', model), ('res_id', '=', record.id), ('type', '=', 'binary')], limit=5)
        return {'result': [{'file': f.name, 'text': self._file_text(f) or self.env._("(no readable text)")}
                           for f in files],
                'label': self.env._("Read %s attached files", len(files))}

    def _tool_read_discussion(self, model, id):  # noqa: A002  pylint: disable=redefined-builtin
        record = self._record(model, id)
        messages = self.env['mail.message'].search([
            ('model', '=', model), ('res_id', '=', record.id), ('message_type', 'in', ('comment', 'email'))],
            limit=30) if hasattr(record, 'message_post') else []
        self._remember(*[m.author_id.name for m in messages])
        return {'result': [{'date': str(m.date), 'partner_name': m.author_id.name or m.email_from or '',
                            'text': html2plaintext(m.body or '')[:2000]} for m in messages],
                'label': self.env._("Read the messages of %s", record.display_name)}

    @api.model
    def _file_text(self, attachment, limit=30000):
        """Plain text of a PDF, spreadsheet or text file; '' for anything else or a broken file."""
        data, kind, name = attachment.raw or b'', attachment.mimetype or '', (attachment.name or '').lower()
        if len(data) > 12 * 1024 * 1024:
            return ''
        try:
            if kind == 'application/pdf' or name.endswith('.pdf'):
                from odoo.tools.pdf import PdfFileReader  # noqa: PLC0415
                import io  # noqa: PLC0415
                reader, parts = PdfFileReader(io.BytesIO(data), strict=False), []
                for page in list(reader.pages)[:40]:
                    parts.append(page.extract_text() or '')
                    if sum(map(len, parts)) > limit:
                        break
                return '\n'.join(parts)[:limit].strip()
            if name.endswith('.xlsx'):
                import io  # noqa: PLC0415
                import openpyxl  # noqa: PLC0415
                book, parts, size = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True), [], 0
                for sheet in book.worksheets[:5]:
                    parts.append('# %s' % sheet.title)
                    for row in sheet.iter_rows(max_row=2000, max_col=40, values_only=True):
                        if any(cell is not None for cell in row):
                            parts.append(' | '.join('' if cell is None else str(cell) for cell in row))
                            size += len(parts[-1])
                            if size > limit:
                                return '\n'.join(parts)[:limit]
                return '\n'.join(parts)[:limit]
            if kind.startswith('text/') or name.endswith(('.csv', '.txt', '.md', '.json', '.xml')):
                return data.decode('utf-8', 'replace')[:limit]
        except Exception:  # noqa: BLE001  a damaged file is a file without text, not a crash
            _logger.info("AI assistant: attachment %s has no readable text", attachment.id)
        return ''

    # ------------------------------------------------------------ screens
    def _record(self, model, res_id):
        record = self._kind(model).browse(int(res_id or 0)).exists()
        if not record:
            raise UserError(self.env._("This record does not exist."))
        record.check_access('read')
        return record

    def _tool_open_record(self, model, id):  # noqa: A002  pylint: disable=redefined-builtin
        record = self._record(model, id)
        return {'result': 'opened', 'label': self.env._("Opened %s", record.display_name),
                'action': {'type': 'ir.actions.act_window', 'res_model': model, 'res_id': record.id,
                           'views': [[False, 'form']], 'target': 'current', 'name': record.display_name}}

    def _tool_open_view(self, model, title, view, domain=None, groupby=None, measure=None, graph_type=None):
        Model = self._kind(model)
        if view not in ('list', 'kanban', 'pivot', 'graph', 'calendar'):
            view = 'list'
        if not self.env['ir.ui.view'].sudo().search_count([('model', '=', model), ('type', '=', view)], limit=1) \
                and view in ('kanban', 'calendar'):
            view = 'list'
        domain, groupby = self._domain(Model, domain or []), [str(g) for g in groupby or []][:3]
        for spec in groupby + ([str(measure)] if measure and measure != '__count' else []):
            self._path(Model, spec)
        count = Model.search_count(domain, limit=100000)
        context = {}
        if view == 'graph':
            context = {'graph_groupbys': groupby, 'graph_mode': graph_type or 'bar',
                       'graph_measure': (measure or '__count').split(':')[0]}
        elif view == 'pivot':
            context = {'pivot_row_groupby': groupby[:1], 'pivot_column_groupby': groupby[1:],
                       'pivot_measures': [(measure or '__count').split(':')[0]]}
        elif groupby:
            context = {'group_by': groupby}
        views = [[False, view]] + ([[False, 'form']] if view in ('list', 'kanban', 'calendar') else [[False, 'list']])
        return {'result': {'shown': count}, 'label': self.env._("Opened: %s", str(title)[:80]),
                'action': {'type': 'ir.actions.act_window', 'res_model': model, 'name': str(title)[:80],
                           'views': views, 'domain': domain, 'context': context, 'target': 'current'}}

    def _tool_draft_email(self, model, id, subject, body):  # noqa: A002  pylint: disable=redefined-builtin
        record = self._record(model, id)
        if not hasattr(record, 'message_post'):
            raise UserError(self.env._("No message can be written on this record."))
        partner = record if model == 'res.partner' else record['partner_id'] if 'partner_id' in record._fields \
            and record._fields['partner_id'].comodel_name == 'res.partner' else self.env['res.partner']
        from markupsafe import Markup, escape  # noqa: PLC0415
        html = Markup('').join(Markup('<p>%s</p>') % Markup('<br/>').join(escape(line) for line in part.split('\n'))
                               for part in str(body)[:20000].split('\n\n') if part.strip())
        return {'result': 'The draft is open on the screen. It is not sent.',
                'label': self.env._("Opened an e-mail draft"),
                'action': {'type': 'ir.actions.act_window', 'res_model': 'mail.compose.message',
                           'views': [[False, 'form']], 'target': 'new', 'name': self.env._("Compose Email"),
                           'context': {'default_model': model, 'default_res_ids': record.ids,
                                       'default_composition_mode': 'comment', 'default_subject': str(subject)[:200],
                                       'default_body': html, 'default_partner_ids': partner.ids}}}

    # ------------------------------------------------------------ the system itself
    def _screens(self):
        """{menu id: (path, English path)} of the screens this person has in the menus, applications first."""
        Menu, out = self.env['ir.ui.menu'], {}
        for lang in (self.env.lang, 'en_US'):
            tree = Menu.with_context(lang=lang).load_menus(False)

            def walk(node, trail):
                for child in node['children']:
                    menu = tree[child]
                    path = trail + [menu['name']]
                    if menu['action_id'] or not trail:
                        out.setdefault(child, []).append(' > '.join(path))
                    walk(menu, path)
            walk(tree['root'], [])
        return out

    def _tool_find_screens(self, text=''):
        def plain(word):
            # one spelling for the Arabic letters people write either way, and no article
            word = word.lower().translate(str.maketrans('أإآىة', 'ااايه'))
            return word[2:] if word.startswith('ال') and len(word) > 4 else word
        words = [plain(w) for w in str(text)[:80].split() if len(w) > 1][:5]
        found = []
        for menu, paths in self._screens().items():
            shown, paths = paths[0], [' '.join(map(plain, path.split(' '))) for path in paths]
            score = sum(any(w in path.lower() for path in paths) for w in words)
            last = sum(any(w in path.lower().split(' > ')[-1] for path in paths) for w in words)
            if score or not words and ' > ' not in shown:
                found.append((-score, -last, len(shown), menu, shown))
        return {'result': [{'menu': row[3], 'path': row[4]} for row in sorted(found)[:30]],
                'label': self.env._("Looked for the right screen")}

    def _tool_open_screen(self, menu):
        paths = self._screens().get(int(menu or 0))
        action = paths and self.env['ir.ui.menu'].browse(int(menu)).sudo().action
        if not action:
            raise UserError(self.env._("There is no such screen in this person's menus."))
        return {'result': {'opened': paths[0]}, 'label': self.env._("Opened: %s", paths[0]),
                'action': action._get_action_dict()}

    def _tool_describe_screen(self, model):
        Model = self._kind(model)
        arch = etree.fromstring(Model.get_view(view_type='form')['arch'])
        known = self._readable(Model)

        def shown(node):
            return node.get('invisible') not in ('1', 'True')
        buttons = [{'button': node.get('string'), 'only_when_not': node.get('invisible') or None}
                   for node in arch.iter('button') if node.get('string') and shown(node)]
        screen = {
            'screen': self._label(Model), 'buttons': buttons[:40],
            'tabs': [node.get('string') for node in arch.iter('page') if node.get('string') and shown(node)],
            'required_fields': [info['string'] for info in known.values()
                                if info.get('required') and not info.get('readonly')][:20]}
        return {'result': screen, 'label': self.env._("Read the screen of %s", self._label(Model))}

    # ------------------------------------------------------------ figures
    def _tool_business_overview(self, question=''):
        service = self.env['ncollection.ai.context']
        built = service._build(specs=service._default_specs() + ai_topics.select_specs(str(question)[:500]),
                               max_tokens=3000)
        return {'result': built['sections'], 'label': self.env._("Read the company's figures")}

    def _reports(self):
        """{key: model} of the financial reports this person may run."""
        Engine = self.env.get('ncollection.account.report')
        if Engine is None or not self.env.user.has_group('account.group_account_readonly'):
            return {}
        out = {}
        for name in self.env.registry.descendants([Engine._name], '_inherit'):
            Model = self.env.get(name)
            if Model is not None and not Model._abstract and Model.has_access('create') and '.oca' not in name:
                out[name.replace('ncollection.account.report.', '').replace('.', '_')] = name
        return out

    def _tool_accounting_report(self, report, date_from, date_to, **kwargs):
        model = self._reports().get(report)
        if not model:
            raise UserError(self.env._("This is not a financial report."))
        dates = {'date_from': str(fields.Date.to_date(date_from)), 'date_to': str(fields.Date.to_date(date_to))}
        data = self.env['ncollection.report.service'].nc_report_run(model, dates)
        if data.get('error'):
            raise UserError(data['error'])
        columns = {c['key']: c.get('label') or c['key'] for c in data['columns']}
        for partner in self.env['res.partner'].search([('name', 'in', [r.get('name') for r in data['rows'][:120]])]):
            self._title(partner)
        rows = [{'line': row.get('name'), **{columns[k]: row.get(k) for k in columns
                                             if isinstance(row.get(k), (int, float)) and k != 'name'}}
                for row in data['rows'][:120]]
        out = {'result': {'rows': rows, 'more': max(0, len(data['rows']) - 120)},
               'label': self.env._("Read the report: %s", self._label(self.env[model]))}
        if kwargs.get('open'):
            out['action'] = {'type': 'ir.actions.client', 'tag': 'ncollection_account_reports.report_viewer',
                             'name': self._label(self.env[model]), 'target': 'current',
                             'context': {'nc_report_model': model, 'nc_report_filters': dates}}
        return out

    def _tool_accounting_checks(self, date_from, date_to):
        start, end = fields.Date.to_date(date_from), fields.Date.to_date(date_to)
        company = ('company_id', '=', self.env.company.id)
        period = [company, ('date', '>=', start), ('date', '<=', end)]
        Move, posted = self.env['account.move'], ('state', '=', 'posted')
        invoices = ('move_type', 'in', ('out_invoice', 'out_refund', 'in_invoice', 'in_refund'))
        doubles = [{'supplier': self._title(partner), 'reference': ref, 'amount': amount, 'bills': count}
                   for partner, ref, amount, count in Move._read_group(
                       [company, ('state', '!=', 'cancel'), ('move_type', '=', 'in_invoice'), ('ref', '!=', False),
                        ('invoice_date', '>=', start), ('invoice_date', '<=', end)],
                       ['partner_id', 'ref', 'amount_total'], ['__count'], having=[('__count', '>', 1)], limit=20)]
        no_number = [self._title(partner) for partner, in Move._read_group(
            period + [posted, ('move_type', '=', 'in_invoice'), ('amount_tax', '>', 0),
                      ('partner_id.vat', '=', False)],
            ['partner_id'], limit=20)]
        overdue = Move._read_group([company, posted, ('move_type', '=', 'out_invoice'), ('amount_residual', '>', 0),
                                    ('invoice_date_due', '<', fields.Date.context_today(self))], [],
                                   ['__count', 'amount_residual_signed:sum'])[0]
        return {'result': {
            'draft_entries': Move.search_count(period + [('state', '=', 'draft')]),
            'invoices_without_tax': Move.search_count(period + [posted, invoices,
                                                                ('invoice_line_ids.tax_ids', '=', False)]),
            'possible_duplicate_bills': doubles,
            'suppliers_without_tax_number': [{'supplier': name} for name in no_number],
            'bank_lines_not_matched': self.env['account.bank.statement.line'].search_count(
                period + [('is_reconciled', '=', False)]),
            'overdue_customer_invoices': {'count': overdue[0], 'amount': overdue[1]},
        }, 'label': self.env._("Checked the books of the period")}

    # ------------------------------------------------------------ writing: a proposal, never a write
    def _tool_create_record(self, model, values, reason='', attach_files=False):
        Model = self._kind(model, 'create')
        vals, shown = self._values(Model, values)
        required = [i['string'] for n, i in self._readable(Model).items()
                    if i.get('required') and not i.get('readonly') and n not in vals
                    and not Model.default_get([n]).get(n) and not Model._fields[n].compute]
        if required:
            raise UserError(self.env._("Still needed: %s", ', '.join(required[:8])))
        return {'proposal': {'kind': 'create', 'model': model, 'title': self._label(Model), 'values': vals,
                             'reason': str(reason or '')[:300], 'attach_files': bool(attach_files),
                             'lines': [{'label': label, 'new': new} for label, new in shown]}}

    def _tool_update_records(self, model, ids, values, reason=''):
        Model = self._kind(model, 'write')
        records = Model.browse([int(i) for i in ids or []][:_MAX_WRITE + 1]).exists()
        if not records or len(records) > _MAX_WRITE:
            raise UserError(self.env._("Choose between 1 and %s records.", _MAX_WRITE))
        records.check_access('write')
        vals, shown = self._values(Model, values)
        lines = []
        for (label, new), name in zip(shown, vals):
            olds = {self._shown(record, name) for record in records}
            lines.append({'label': label, 'old': olds.pop() if len(olds) == 1 else self.env._("(different values)"),
                          'new': new})
        return {'proposal': {'kind': 'update', 'model': model, 'ids': records.ids, 'title': self._label(Model),
                             'records': records[:10].mapped('display_name'), 'count': len(records), 'values': vals,
                             'reason': str(reason or '')[:300], 'lines': lines,
                             'stamp': str(max(records.mapped('write_date')))}}

    def _shown(self, record, name):
        field, value = record._fields[name], record[name]
        if field.relational:
            return ', '.join(value[:5].mapped('display_name')) + (' …' if len(value) > 5 else '')
        if field.type == 'boolean':
            return self.env._("Yes") if value else self.env._("No")
        if field.type == 'html':
            return html2plaintext(value or '')[:200]
        return str(field.convert_to_export(value, record) if value not in (False, None) else '')[:200]

    def _values(self, Model, values, depth=0):
        """(values ready for the ORM, [(label, what the person reads)]), or a refusal the assistant can act on."""
        if not isinstance(values, dict) or not values:
            raise UserError(self.env._("No values were given."))
        known, vals, shown = self._readable(Model), {}, []
        for name, value in values.items():
            info = known.get(name)
            if not info or name == 'id' or info.get('readonly') and not Model._fields[name].inverse:
                raise UserError(self.env._("This field cannot be changed: %s", str(name)[:80]))
            kind, text = info['type'], value
            if value in (None, '', False) and kind != 'boolean':
                value, text = False, ''
            elif kind == 'many2one':
                target = self._pick(info['relation'], value)
                value, text = target.id, target.display_name
            elif kind == 'many2many':
                targets = self.env[info['relation']].browse()
                for one in value if isinstance(value, list) else [value]:
                    targets |= self._pick(info['relation'], one)
                value, text = [Command.set(targets.ids)], ', '.join(targets.mapped('display_name'))
            elif kind == 'one2many':
                if depth or not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
                    raise UserError(self.env._("This field cannot be changed: %s", str(name)[:80]))
                # the lines of an invoice are written with it; no other closed kind may slip in as somebody's line
                own = (Model._name, info['relation']) == ('account.move', 'account.move.line')
                Line = self.env[info['relation']] if own else self._kind(info['relation'], 'create')
                rows = [self._values(Line, row, depth + 1) for row in value[:100]]
                value = [Command.create(row[0]) for row in rows]
                text = '\n'.join(' · '.join(str(t) for _l, t in row[1]) for row in rows)
            elif kind == 'selection':
                options = dict(info['selection'])
                key = next((k for k, label in options.items() if value in (k, label)), None)
                if key is None:
                    raise UserError(self.env._("%(field)s accepts: %(options)s", field=info['string'],
                                               options=', '.join(str(k) for k in options)))
                value, text = key, options[key]
            elif kind in ('integer', 'float', 'monetary'):
                try:
                    value = int(value) if kind == 'integer' else float(value)
                except (TypeError, ValueError):
                    raise UserError(self.env._("%s needs a number.", info['string'])) from None
                text = '{:,}'.format(value)
            elif kind in ('date', 'datetime'):
                try:
                    value = str(fields.Date.to_date(value) if kind == 'date' else fields.Datetime.to_datetime(value))
                except (TypeError, ValueError):
                    raise UserError(self.env._("%s needs a date.", info['string'])) from None
                text = value
            elif kind == 'boolean':
                value = bool(value)
                text = self.env._("Yes") if value else self.env._("No")
            else:
                text = value = str(value)[:20000]
                if kind == 'html':
                    from markupsafe import Markup, escape  # noqa: PLC0415
                    value = str(Markup('<p>%s</p>') % Markup('<br/>').join(escape(li) for li in value.split('\n')))
            vals[name] = value
            shown.append((info['string'], str(text)[:2000]))
        return vals, shown

    def _pick(self, model, value):
        """One existing record from an id or an exact name; never the first of several."""
        Model = self.env[model]
        if model.startswith(_DENIED_PREFIXES):
            raise UserError(self.env._("There are no such records: %s", model))
        if isinstance(value, dict):
            value = value.get('id') or value.get('name')
        if isinstance(value, int) or str(value).isdigit():
            found = Model.search([('id', '=', int(value))])
        else:
            pairs = Model.name_search(str(value)[:200], operator='=', limit=2) \
                or Model.name_search(str(value)[:200], operator='ilike', limit=2)
            found = Model.browse([pair[0] for pair in pairs])
        if len(found) != 1:
            raise UserError(self.env._("“%(value)s” matches %(count)s records of %(kind)s. Search and use the id.",
                                       value=str(value)[:80], count=len(found) or 0, kind=self._label(Model)))
        return found

    @api.model
    def _apply(self, proposal):
        """Run a confirmed proposal as the person who confirmed it. Values come from the stored proposal, not the
        browser."""
        if proposal.get('company_id', self.env.company.id) != self.env.company.id:
            raise UserError(self.env._("This card was made in another company. Switch back to it, or ask again."))
        Model = self._kind(proposal['model'], 'create' if proposal['kind'] == 'create' else 'write')
        vals = proposal['values']
        if proposal['kind'] == 'create':
            records = Model.create(vals)
        else:
            records = Model.browse(proposal['ids']).exists()
            if len(records) != len(proposal['ids']) or str(max(records.mapped('write_date'))) != proposal['stamp']:
                raise UserError(self.env._("These records changed since the card was shown. Ask again."))
            records.write(vals)
        records.env.flush_all()
        return records


REFUSALS = (UserError, AccessError, ValidationError)
