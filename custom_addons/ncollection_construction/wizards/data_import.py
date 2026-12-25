# -*- coding: utf-8 -*-
"""Staged import: upload, match the columns, check every row, read the errors, then import what was checked.

* Nothing is written to the business documents before **Import**. **Check** runs the real creation inside a savepoint
  that is always rolled back, so what passes is what would really be accepted, by the same rules as a person typing it.
* A column that could mean two things STOPS the import until the user chooses; it is never guessed.
* Every imported record keeps its external reference. The same file twice creates nothing twice.
* All or nothing: one bad row and no row is written. The errors name the row.
* Opening balances (certified quantities, custodies, paid requests, posted expenses) are marked as opening: they never
  post an entry or a payment."""
import base64
import csv
import datetime
import io
import re
import unicodedata

import openpyxl
import xlsxwriter

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

MAX_ROWS, MAX_BYTES = 10000, 10 * 1024 * 1024


class RowError(Exception):
    """What is wrong with one row, in words."""


def plain(value):
    """Compare headers and codes without case, accents, punctuation or Arabic letter variants."""
    value = unicodedata.normalize('NFKC', str(value or '')).strip().lower()
    value = re.sub('[\u064b-\u0652\u0640]', '', value)
    value = re.sub('[أإآ]', 'ا', value).replace('ة', 'ه').replace('ى', 'ي')
    return re.sub(r'[\W_]+', ' ', value).strip()


class ConstructionImport(models.Model):
    _name = 'ncollection.construction.import'
    _description = 'Construction import'
    _order = 'id desc'

    name = fields.Char(compute='_compute_name')
    kind = fields.Selection(selection='_selection_kind', required=True, default='projects')
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company, readonly=True)
    project_id = fields.Many2one('project.project',
                                 domain="[('is_construction', '=', True), ('company_id', '=', company_id)]",
                                 help="Used for the rows that name no project.")
    contract_id = fields.Many2one('ncollection.construction.contract', domain="[('company_id', '=', company_id)]",
                                  help="Used for the rows that name no contract.")
    file = fields.Binary(attachment=True, required=True)
    filename = fields.Char()
    state = fields.Selection([('draft', 'Uploaded'), ('checked', 'Checked'), ('done', 'Imported')], default='draft',
                             readonly=True, copy=False)
    column_ids = fields.One2many('ncollection.construction.import.column', 'import_id', string='Columns')
    error_ids = fields.One2many('ncollection.construction.import.error', 'import_id', string='Errors', readonly=True)
    row_count = fields.Integer(readonly=True)
    new_count = fields.Integer(string='New', readonly=True)
    known_count = fields.Integer(string='Already here', readonly=True)

    @api.depends('kind', 'filename')
    def _compute_name(self):
        for batch in self:
            batch.name = '%s %s' % (dict(self._selection_kind()).get(batch.kind, ''), batch.filename or '')

    def write(self, vals):
        if {'file', 'kind', 'project_id', 'contract_id'} & set(vals):
            if any(batch.state == 'done' for batch in self):
                raise UserError(self.env._("This file was already imported."))
            vals = {**vals, 'state': 'draft'}
            if {'file', 'kind'} & set(vals):
                vals['column_ids'] = [(5, 0, 0)]
        return super().write(vals)

    # ------------------------------------------------------------------ what can be imported
    @api.model
    def _specs(self):
        """kind: (label, needed group, [(field, label, required, synonyms)])"""
        ref = ('ref', self.env._("Reference"), True, 'external id;id;المرجع;معرف')
        project = ('project', self.env._("Project"), False, 'project code;المشروع;كود المشروع')
        contract = ('contract', self.env._("Contract"), False, 'contract number;contract reference;العقد;رقم العقد')
        item = ('item', self.env._("Item code"), False, 'code;boq code;work item;كود البند;البند')
        item_must = (item[0], item[1], True, item[3])
        date = ('date', self.env._("Date"), False, 'التاريخ')
        party = ('partner', self.env._("Party"), True,
                 'customer;vendor;subcontractor;client;العميل;الطرف;المقاول;المورد;المالك')
        unit = ('uom', self.env._("Unit"), False, 'uom;unit of measure;الوحده;وحده القياس')
        qty = ('quantity', self.env._("Quantity"), True, 'qty;الكميه')
        amount = ('amount', self.env._("Amount"), True, 'value;المبلغ;القيمه')
        return {
            'projects': (self.env._("Projects"), 'manager', [
                ref, ('name', self.env._("Name"), True, 'project;project name;اسم المشروع;المشروع'),
                ('code', self.env._("Code"), False, 'project code;كود المشروع'),
                ('partner', self.env._("Owner"), False, 'customer;client;العميل;المالك'),
                ('type', self.env._("Type"), False, 'project type;نوع المشروع;النوع'),
                ('location', self.env._("Location"), False, 'site;الموقع'),
                ('date_start', self.env._("Start"), False, 'start date;تاريخ البدايه;البدايه'),
                ('date_end', self.env._("End"), False, 'end date;تاريخ النهايه;النهايه'),
                ('value', self.env._("Expected value"), False, 'value;القيمه')]),
            'contracts': (self.env._("Contracts"), 'manager', self._contract_columns(ref, project, party)),
            'subcontracts': (self.env._("Subcontracts with items"), 'manager',
                             self._contract_columns(ref, project, party) + [
                ('item', self.env._("Owner item code"), True, 'item code;code;كود البند;البند'),
                ('quantity', self.env._("Quantity"), True, 'qty;الكميه'),
                ('price', self.env._("Price"), True, 'unit price;rate;السعر;الفئه')]),
            'boq': (self.env._("BOQ"), 'surveyor', [
                contract, ('code', self.env._("Code"), True, 'item code;الكود;كود البند'),
                ('parent', self.env._("Parent code"), False, 'parent;الاب;كود الاب'),
                ('kind', self.env._("Level"), False, 'type;kind;المستوي;النوع'),
                ('name', self.env._("Description"), True, 'item;work item;الوصف;البيان;البند'), unit,
                ('quantity', self.env._("Quantity"), False, 'qty;الكميه'),
                ('price', self.env._("Price"), False, 'unit price;rate;selling price;السعر;سعر البيع;الفئه'),
                ('cost', self.env._("Cost"), False, 'unit cost;التكلفه;سعر التكلفه'),
                ('weight', self.env._("Weight"), False, 'الوزن')]),
            'materials': (self.env._("Materials of the BOQ"), 'surveyor', [
                contract, item_must,
                ('product', self.env._("Product"), True,
                 'material;product code;sku;internal reference;كود الصنف;الصنف;الماده'),
                ('factor', self.env._("Per unit"), True, 'factor;consumption;المعامل;معدل الاستهلاك'), unit,
                ('waste', self.env._("Waste %"), False, 'waste;الهالك'),
                ('cost', self.env._("Unit cost"), False, 'cost;التكلفه')]),
            'checklist': (self.env._("Checks of a plan"), 'quality', [
                project, ('plan', self.env._("Plan code"), True, 'itp;plan;كود الخطه;الخطه'),
                ('plan_name', self.env._("Plan name"), False, 'اسم الخطه'),
                ('code', self.env._("Check code"), True, 'code;كود الفحص;الكود'),
                ('name', self.env._("Check"), True, 'test;description;الفحص;الوصف;الاختبار'),
                ('criteria', self.env._("Acceptance criteria"), False, 'criteria;معيار القبول')]),
            'expenses': (self.env._("Expenses already in the books"), 'accountant', [
                ref, project, date, ('name', self.env._("Description"), True, 'الوصف;البيان'), amount,
                ('kind', self.env._("Cost type"), False, 'type;نوع التكلفه;النوع'),
                item, ('partner', self.env._("Paid to"), False, 'vendor;المورد'),
                ('entry', self.env._("Journal entry"), True, 'entry;move;القيد;رقم القيد')]),
            'custodies': (self.env._("Opening custodies"), 'accountant', [
                ref, project, ('partner', self.env._("Holder"), True, 'employee;الحافظ;الموظف;صاحب العهده'), date,
                amount,
                ('purpose', self.env._("Purpose"), False, 'الغرض'),
                ('due_date', self.env._("Settle by"), False, 'due date;تاريخ الاستحقاق'),
                ('site', self.env._("Site"), False, 'الموقع')]),
            'payments': (self.env._("Payment requests"), 'accountant', [
                ref, project, ('partner', self.env._("Pay to"), True, 'vendor;المستفيد;المورد'), date, amount,
                ('purpose', self.env._("Purpose"), True, 'الغرض;البيان'),
                ('bill', self.env._("Bill"), True, 'vendor bill;الفاتوره;رقم الفاتوره'),
                ('paid', self.env._("Paid"), False, 'is paid;مدفوع')]),
            'certified': (self.env._("Certified before this system"), 'accountant',
                          [ref, contract, item_must, date, qty,
                           ('retention', self.env._("Retention still held"), False,
                            'retention held;retention balance;رصيد التامين;التامين المحتجز'),
                           ('advance', self.env._("Advance still to recover"), False,
                            'advance balance;رصيد الدفعه المقدمه')]),
        }

    @api.model
    def _contract_columns(self, ref, project, party):
        return [ref, (project[0], project[1], True, project[3]), party,
                ('title', self.env._("Subject"), True, 'title;name;الموضوع;اسم العقد'),
                ('date', self.env._("Signed on"), False, 'date;تاريخ العقد;التاريخ'),
                ('date_start', self.env._("Start"), False, 'start date;البدايه'),
                ('date_end', self.env._("End"), False, 'end date;النهايه'),
                ('currency', self.env._("Currency"), False, 'العمله'),
                ('retention', self.env._("Retention %"), False, 'retention;التامين;نسبه التامين;ضمان الاعمال'),
                ('advance', self.env._("Advance"), False, 'advance payment;الدفعه المقدمه'),
                ('recovery', self.env._("Advance recovery %"), False, 'recovery;نسبه استرداد الدفعه')]

    @api.model
    def _selection_kind(self):
        return [(kind, spec[0]) for kind, spec in self._specs().items()]

    @api.model
    def _template_file(self, kind):
        stream = io.BytesIO()
        book = xlsxwriter.Workbook(stream, {'in_memory': True, 'strings_to_formulas': False})
        sheet = book.add_worksheet()
        if self.env['ncollection.construction.printable']._rtl():
            sheet.right_to_left()
        must = book.add_format({'bold': True, 'bg_color': '#FCE4D6', 'border': 1})
        may = book.add_format({'bold': True, 'border': 1})
        for index, (_name, label, required, _synonyms) in enumerate(self._specs()[kind][2]):
            sheet.write_string(0, index, label, must if required else may)
        sheet.set_column(0, len(self._specs()[kind][2]), 20)
        book.close()
        return stream.getvalue()

    def action_template(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'target': 'self',
                'url': '/ncollection/construction/import/template/%s' % self.kind}

    # ------------------------------------------------------------------ reading the file
    def _require_kind(self):
        self.ensure_one()
        role = 'ncollection_construction.group_%s' % self._specs()[self.kind][1]
        if not self.env.su and not self.env.user.has_group(role):
            raise AccessError(self.env._("Your Construction role does not allow this."))

    def _rows_of(self):
        """[(row number, [values])], header first."""
        self.ensure_one()
        content = base64.b64decode(self.file or b'')
        if not content or len(content) > MAX_BYTES:
            raise UserError(self.env._("Upload an Excel or CSV file of 10 MB at most."))
        if content[:2] == b'PK':
            try:
                book = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            except Exception as error:      # whatever a broken workbook raises: one message
                raise UserError(self.env._("This is not a readable Excel file.")) from error
            rows = [list(row) for row in book.worksheets[0].iter_rows(values_only=True, max_row=MAX_ROWS + 2)]
        else:
            try:
                rows = list(csv.reader(io.StringIO(content.decode('utf-8-sig'))))
            except (UnicodeDecodeError, csv.Error) as error:
                raise UserError(self.env._("Save the file as Excel or as CSV in UTF-8.")) from error
        table = [(number, row) for number, row in enumerate(rows, 1) if any(str(v or '').strip() for v in row)]
        if len(table) < 2:
            raise UserError(self.env._("The file has no rows."))
        if len(table) > MAX_ROWS + 1:
            raise UserError(self.env._("Import %s rows at most at a time.", MAX_ROWS))
        return table

    def action_match(self):
        """Read the header and propose what each column is."""
        self._require_kind()
        if self.state == 'done':
            raise UserError(self.env._("This file was already imported."))
        header = self._rows_of()[0][1]
        names = {}
        for field, label, _required, synonyms in self._specs()[self.kind][2]:
            for name in [label, field.replace('_', ' ')] + synonyms.split(';'):
                names.setdefault(plain(name), [])
                if field not in names[plain(name)]:
                    names[plain(name)].append(field)
        own = {plain(label): field for field, label, _required, _synonyms in self._specs()[self.kind][2]}
        columns, taken = [], {}
        for index, title in enumerate(header):
            if not str(title or '').strip():
                continue
            found = [own[plain(title)]] if plain(title) in own else names.get(plain(title), [])
            for field in found:
                taken.setdefault(field, []).append(index)
            columns.append((index, str(title).strip(), found))
        # its exact name wins over a synonym in another column; two equal claims stay open
        exact = {own[plain(title)] for _i, title, _f in columns if plain(title) in own}
        values = []
        for index, title, found in columns:
            unsure = len(found) > 1 or any(len(taken[f]) > 1 and not (f in exact and plain(title) in own)
                                           for f in found)
            if len(found) == 1 and found[0] in exact and plain(title) not in own:
                found, unsure = [], False
            values.append((0, 0,
                           {'position': index, 'title': title, 'field': found[0] if found and not unsure else False,
                            'status': 'unsure' if unsure else 'matched' if found else 'ignored'}))
        self.write({'column_ids': [(5, 0, 0)] + values})
        self.sudo().write({'state': 'draft', 'error_ids': [(5, 0, 0)], 'row_count': 0, 'new_count': 0,
                           'known_count': 0})
        return True

    def _rows(self):
        columns = self.column_ids
        if not columns:
            self.action_match()
            columns = self.column_ids
        unsure = columns.filtered(lambda c: c.status == 'unsure' and not c.field)
        if unsure:
            raise UserError(self.env._("Choose what these columns are, or mark them as ignored: %s",
                                       ', '.join(unsure.mapped('title'))))
        chosen = columns.filtered('field')
        if len(set(chosen.mapped('field'))) != len(chosen):
            raise UserError(self.env._("Two columns are matched to the same field."))
        missing = [label for field, label, required, _s in self._specs()[self.kind][2]
                   if required and field not in chosen.mapped('field')]
        if missing:
            raise UserError(self.env._("These columns are required: %s", ', '.join(missing)))
        result = []
        for number, row in self._rows_of()[1:]:
            values = {c.field: row[c.position] if c.position < len(row) else None for c in chosen}
            result.append((number, {k: v.strip() if isinstance(v, str) else v for k, v in values.items()}))
        return result

    # ------------------------------------------------------------------ check and import
    def action_check(self):
        self._require_kind()
        if self.state == 'done':
            raise UserError(self.env._("This file was already imported."))
        rows = self._rows()
        savepoint = self.env.cr.savepoint(flush=True)
        try:
            errors, new, known = self._process(rows)
        finally:
            savepoint.close(rollback=True)
            self.env.invalidate_all(flush=False)
        self.sudo().write({
            'error_ids': [(5, 0, 0)] + [(0, 0, {'row': row, 'message': message}) for row, message in errors],
            'state': 'draft' if errors else 'checked', 'row_count': len(rows), 'new_count': new, 'known_count': known})
        return True

    def action_import(self):
        self._require_kind()
        self.env.cr.execute('SELECT id FROM ncollection_construction_import WHERE id = %s FOR UPDATE', [self.id])
        if self.state != 'checked':
            raise UserError(self.env._("Check the file first."))
        errors, new, known = self._process(self._rows())
        if errors:
            raise UserError(self.env._("Row %(row)s: %(message)s", row=errors[0][0], message=errors[0][1]))
        self.sudo().write({'state': 'done', 'new_count': new, 'known_count': known})
        return True

    def _process(self, rows):
        errors, counts = [], {'new': 0, 'known': 0}
        required = [f for f, _l, must, _s in self._specs()[self.kind][2] if must]
        labels = {f: label for f, label, _m, _s in self._specs()[self.kind][2]}
        good = []
        for number, values in rows:
            empty = [labels[f] for f in required if values.get(f) in (None, '')]
            if empty:
                errors.append((number, self.env._("Missing: %s", ', '.join(empty))))
            else:
                good.append((number, values))
        importer = getattr(self, '_import_%s' % self.kind)
        for batch in self._batches(good):
            try:
                with self.env.cr.savepoint():
                    counts['new' if importer(batch) else 'known'] += len(batch)
                    self.env.flush_all()
            except RowError as error:
                errors.append((error.args[1] if len(error.args) > 1 else batch[0][0], str(error.args[0])))
            except (UserError, ValidationError, AccessError) as error:
                errors.append((batch[0][0], str(error.args[0] if error.args else error)))
            except Exception as error:      # noqa: BLE001 - a database refusal (unique key...) is an error of the row
                if not hasattr(error, 'pgcode'):
                    raise
                errors.append((batch[0][0], self.env._("Refused by the database: this looks like a duplicate.")))
        return sorted(errors), counts['new'], counts['known']

    def _batches(self, rows):
        """Rows that make ONE document go together."""
        key = {'boq': 'contract', 'materials': None, 'subcontracts': 'ref', 'checklist': 'plan', 'certified': 'ref',
               'expenses': 'ref'}.get(self.kind)
        if not key:
            return [[row] for row in rows]
        groups = {}
        for number, values in rows:
            groups.setdefault(plain(values.get(key)), []).append((number, values))
        return list(groups.values())

    # ------------------------------------------------------------------ external references
    def _known(self, model, reference):
        name = self._xmlid(model, reference)
        record = self.env.ref('__construction_import__.%s' % name, raise_if_not_found=False)
        if not record or record._name != model:
            return self.env[model]
        record.check_access('read')
        if 'state' in record._fields and record.state == 'cancelled':      # refused, so the row may come again
            self.env['ir.model.data'].sudo().search([
                ('module', '=', '__construction_import__'), ('name', '=', name)]).unlink()
            return self.env[model]
        return record

    def _xmlid(self, model, reference):
        clean = re.sub(r'[^\w]+', '_', unicodedata.normalize('NFKC', str(reference)).strip()).lower()
        return '%s_%s_%s' % (self.company_id.id, model.replace('.', '_'), clean)

    def _remember(self, record, reference):
        self.env['ir.model.data'].sudo().create({
            'module': '__construction_import__', 'name': self._xmlid(record._name, reference), 'model': record._name,
            'res_id': record.id, 'noupdate': True})

    # ------------------------------------------------------------------ reading a value
    def _number(self, value, label, default=0.0):
        if value in (None, ''):
            return default
        if isinstance(value, bool):
            raise RowError(self.env._("%s is not a number.", label))
        if isinstance(value, (int, float)):
            return float(value)
        text = unicodedata.normalize('NFKC', str(value)).replace('\u066c', '').replace(',', '')
        text = text.replace('\u066b', '.').strip()
        try:
            return float(text)
        except ValueError:
            raise RowError(self.env._("%(label)s: \"%(value)s\" is not a number.", label=label, value=value)) from None

    def _date(self, value, label, default=None):
        if value in (None, ''):
            return default
        if isinstance(value, datetime.datetime):
            return value.date()
        if isinstance(value, datetime.date):
            return value
        try:
            return datetime.date.fromisoformat(str(value).strip()[:10])
        except ValueError:
            raise RowError(self.env._("%(label)s: write \"%(value)s\" as year-month-day.", label=label,
                                      value=value)) from None

    def _one(self, records, value, label):
        if len(records) == 1:
            return records
        raise RowError(self.env._("%(label)s \"%(value)s\" matches more than one record.", label=label,
                                  value=value) if records
                       else self.env._("%(label)s \"%(value)s\" was not found.", label=label, value=value))

    def _partner(self, value, label):
        Partner, domain = self.env['res.partner'], [('company_id', 'in', (False, self.company_id.id))]
        for field in ('ref', 'vat', 'name'):
            found = Partner.search(domain + [(field, '=', str(value))], limit=2)
            if found:
                return self._one(found, value, label)
        raise RowError(self.env._("%(label)s \"%(value)s\" was not found.", label=label, value=value))

    def _project(self, values):
        value = values.get('project')
        if value in (None, ''):
            if self.project_id:
                self.project_id.check_access('read')
                return self.project_id
            raise RowError(self.env._("Name the project."))
        Project, domain = self.env['project.project'], [('is_construction', '=', True),
                                                        ('company_id', '=', self.company_id.id)]
        found = self._known('project.project', value) or Project.search(domain + [('nc_code', '=', str(value))],
                                                                        limit=2) \
            or Project.search(domain + [('name', '=', str(value))], limit=2)
        return self._one(found, value, self.env._("Project"))

    def _contract(self, values):
        value = values.get('contract')
        if value in (None, ''):
            if self.contract_id:
                self.contract_id.check_access('read')
                return self.contract_id
            raise RowError(self.env._("Name the contract."))
        Contract, domain = self.env['ncollection.construction.contract'], [('company_id', '=', self.company_id.id)]
        found = self._known('ncollection.construction.contract', value) \
            or Contract.search(domain + [('name', '=', str(value))], limit=2) \
            or Contract.search(domain + [('reference', '=', str(value))], limit=2)
        return self._one(found, value, self.env._("Contract"))

    def _uom(self, value):
        Unit = self.env['uom.uom'].with_context(lang='en_US')
        found = Unit.search([('name', '=ilike', str(value))],
                            limit=2) or self.env['uom.uom'].search([('name', '=ilike', str(value))], limit=2)
        return self._one(found, value, self.env._("Unit"))

    def _item(self, contract_or_project, value):
        Item = self.env['ncollection.construction.boq.item']
        field = 'contract_id' if contract_or_project._name == 'ncollection.construction.contract' else 'project_id'
        domain = [(field, '=', contract_or_project.id), ('code', '=', str(value))]
        if field == 'project_id':
            domain.append(('direction', '=', 'owner'))
        return self._one(Item.search(domain, limit=2), value, self.env._("Work item"))

    def _choice(self, model, field, value, default):
        if value in (None, ''):
            return default
        for lang in {self.env.lang, 'en_US'}:
            for key, label in self.env[model].with_context(lang=lang)._fields[field]._description_selection(
                    self.env(context=dict(self.env.context, lang=lang))):
                if plain(value) in (plain(key), plain(label)):
                    return key
        raise RowError(self.env._("\"%s\" is not one of the choices.", value))

    # ------------------------------------------------------------------ one document each
    def _import_projects(self, rows):
        _number, v = rows[0]
        if self._known('project.project', v['ref']):
            return False
        kind = self.env['ncollection.construction.project.type']
        if v.get('type'):
            kind = self._one(kind.search([('name', '=ilike', str(v['type']))], limit=2), v['type'], self.env._("Type"))
        project = self.env['project.project'].create({
            'name': str(v['name']), 'is_construction': True, 'company_id': self.company_id.id,
            **({'nc_code': str(v['code'])} if v.get('code') else {}), 'nc_type_id': kind.id,
            'nc_location': v.get('location') or False,
            'partner_id': self._partner(v['partner'], self.env._("Owner")).id if v.get('partner') else False,
            'date_start': self._date(v.get('date_start'), self.env._("Start")),
            'date': self._date(v.get('date_end'), self.env._("End")),
            'nc_value': self._number(v.get('value'), self.env._("Expected value"))})
        self._remember(project, v['ref'])
        return True

    def _contract_values(self, v, direction):
        currency = self.company_id.currency_id
        if v.get('currency'):
            currency = self._one(self.env['res.currency'].search([('name', '=ilike', str(v['currency']))], limit=2),
                                 v['currency'], self.env._("Currency"))
        return {'direction': direction, 'title': str(v['title']), 'project_id': self._project(v).id,
                'currency_id': currency.id,
                'partner_id': self._partner(v['partner'], self.env._("Party")).id, 'reference': str(v['ref']),
                'date': self._date(v.get('date'), self.env._("Signed on"), fields.Date.context_today(self)),
                'date_start': self._date(v.get('date_start'), self.env._("Start")),
                'date_end': self._date(v.get('date_end'), self.env._("End")),
                'retention_percent': self._number(v.get('retention'), self.env._("Retention %")),
                'advance_amount': self._number(v.get('advance'), self.env._("Advance")),
                'advance_recovery_percent': self._number(v.get('recovery'), self.env._("Advance recovery %"))}

    def _import_contracts(self, rows):
        _number, v = rows[0]
        if self._known('ncollection.construction.contract', v['ref']):
            return False
        contract = self.env['ncollection.construction.contract'].create(self._contract_values(v, 'owner'))
        self._remember(contract, v['ref'])
        return True

    def _import_subcontracts(self, rows):
        first = rows[0][1]
        if self._known('ncollection.construction.contract', first['ref']):
            return False
        project, lines, owner = self._project(first), [], self.env['ncollection.construction.contract']
        for number, v in rows:
            try:
                item = self._item(project, v['item'])
                lines.append((0, 0, {'kind': 'item', 'code': item.code, 'name': item.name, 'uom_id': item.uom_id.id,
                                     'source_item_id': item.id,
                                     'quantity': self._number(v['quantity'], self.env._("Quantity")),
                                     'manual_price': self._number(v['price'], self.env._("Price"))}))
                owner |= item.contract_id
            except RowError as error:
                raise RowError(error.args[0], number) from None
        contract = self.env['ncollection.construction.contract'].create({
            **self._contract_values(first, 'subcontract'),
            'owner_contract_id': owner.id if len(owner) == 1 else False})
        self.env['ncollection.construction.boq'].create({'contract_id': contract.id, 'name': contract.title,
                                                         'line_ids': lines})
        self._remember(contract, first['ref'])
        return True

    def _import_boq(self, rows):
        contract = self._contract(rows[0][1])
        Boq = self.env['ncollection.construction.boq']
        boq = contract.boq_ids.filtered(lambda b: b.revision == 0) or Boq.create(
            {'contract_id': contract.id, 'name': contract.title})
        present = {line.code: line for line in boq.line_ids}
        if present and all(str(v['code']) in present for _n, v in rows):
            return False
        boq._require_editable()
        codes, Line = {}, self.env['ncollection.construction.boq.line']
        for number, v in rows:
            if str(v['code']) in codes:
                raise RowError(self.env._("Code %(code)s is also on row %(row)s.", code=v['code'],
                                          row=codes[str(v['code'])]),
                               number)
            codes[str(v['code'])] = number
        waiting, sequence = list(rows), max(boq.line_ids.mapped('sequence') or [0])
        order = {str(v['code']): index for index, (_n, v) in enumerate(rows)}
        while waiting:
            ready = [r for r in waiting if not r[1].get('parent') or str(r[1]['parent']) in present]
            if not ready:
                raise RowError(self.env._("The parent \"%s\" is not in the BOQ, or the titles go in a circle.",
                                          waiting[0][1]['parent']), waiting[0][0])
            for number, v in ready:
                try:
                    kind = self._choice(Line._name, 'kind', v.get('kind'),
                                        'item' if v.get('uom') else 'sub' if v.get('parent') else 'main')
                    present[str(v['code'])] = Line.create({
                        'boq_id': boq.id, 'code': str(v['code']), 'name': str(v['name']), 'kind': kind,
                        'parent_id': present[str(v['parent'])].id if v.get('parent') else False,
                        'uom_id': self._uom(v['uom']).id if v.get('uom') else False,
                        'quantity': self._number(v.get('quantity'), self.env._("Quantity")),
                        'manual_price': self._number(v.get('price'), self.env._("Price")),
                        **({'manual_cost': self._number(v.get('cost'), self.env._("Cost"))}
                           if v.get('cost') not in (None, '')
                           else {}),
                        'weight': self._number(v.get('weight'), self.env._("Weight")),
                        'sequence': sequence + 10 * (order[str(v['code'])] + 1)})
                except RowError as error:
                    raise RowError(error.args[0], number) from None
                except (UserError, ValidationError) as error:
                    raise RowError(str(error.args[0]), number) from None
            waiting = [r for r in waiting if r not in ready]
        return True

    def _import_materials(self, rows):
        _number, v = rows[0]
        boq = self._contract(v).boq_ids.filtered(lambda b: b.revision == 0)
        line = self._one(boq.line_ids.filtered(lambda x: x.code == str(v['item']) and x.kind == 'item'), v['item'],
                         self.env._("Work item"))
        Product, product = self.env['product.product'], self.env['product.product']
        for field in ('default_code', 'barcode', 'name'):
            product = Product.search([(field, '=', str(v['product'])),
                                      ('company_id', 'in', (False, self.company_id.id))], limit=2)
            if product:
                break
        product = self._one(product, v['product'], self.env._("Product"))
        if product in line.resource_ids.product_id:
            return False
        boq._require_editable()
        self.env['ncollection.construction.resource'].create({
            'line_id': line.id, 'kind': 'material', 'product_id': product.id,
            'uom_id': self._uom(v['uom']).id if v.get('uom') else product.uom_id.id,
            'factor': self._number(v['factor'], self.env._("Per unit")),
            'waste_percent': self._number(v.get('waste'), self.env._("Waste %")),
            'unit_cost': self._number(v.get('cost'), self.env._("Unit cost"), product.standard_price)})
        return True

    def _import_checklist(self, rows):
        first, codes = rows[0][1], {}
        for number, v in rows:
            if plain(v['code']) in codes:
                raise RowError(self.env._("Code %(code)s is also on row %(row)s.", code=v['code'],
                                          row=codes[plain(v['code'])]),
                               number)
            codes[plain(v['code'])] = number
        project, Plan = self._project(first), self.env['ncollection.construction.itp']
        if Plan.search_count([('project_id', '=', project.id), ('code', '=', str(first['plan']))], limit=1):
            return False
        Plan.create({'project_id': project.id, 'code': str(first['plan']),
                     'name': str(first.get('plan_name') or first['plan']),
                     'check_ids': [(0, 0, {'code': str(v['code']), 'name': str(v['name']),
                                           'criteria': v.get('criteria') or False,
                                           'sequence': 10 * index}) for index, (_n, v) in enumerate(rows, 1)]})
        return True

    def _approve_opening(self, record, balance=False):
        """Opening history is a fact, not a decision: the import records it as approved, and the log says so. A
        ``balance`` that later work draws on is different: with separate duties somebody else confirms it."""
        review = balance and self.company_id.sudo().nc_construction_segregation
        record.sudo().write({'submitted_by_id': self.env.user.id, 'approval_round': 1,
                             'state': 'submitted' if review else 'approved'})
        record.sudo()._log('submitted' if review else 'approved')
        record.message_post(body=self.env._("Opening balance from the import %s.", self.filename or self.id))

    def _import_expenses(self, rows):
        first = rows[0][1]
        if self._known('ncollection.construction.expense', first['ref']):
            return False
        project, lines = self._project(first), []
        entry = self._one(self.env['account.move'].search([
            ('name', '=', str(first['entry'])), ('company_id', '=', self.company_id.id), ('state', '=', 'posted')],
            limit=2),
            first['entry'], self.env._("Journal entry"))
        for number, v in rows:
            try:
                lines.append((0, 0, {
                    'name': str(v['name']), 'amount': self._number(v['amount'], self.env._("Amount")),
                    'kind': self._choice('ncollection.construction.expense.line', 'kind', v.get('kind'), 'other'),
                    'item_id': self._item(project, v['item']).id if v.get('item') else False}))
            except RowError as error:
                raise RowError(error.args[0], number) from None
        expense = self.env['ncollection.construction.expense'].sudo().create({
            'title': str(first['name']), 'project_id': project.id,
            'date': self._date(first.get('date'), self.env._("Date"), entry.date),
            'funding': 'posted', 'is_opening': True, 'move_id': entry.id,
            'partner_id': self._partner(first['partner'], self.env._("Paid to")).id if first.get('partner') else False,
            'line_ids': lines})
        cost = sum(entry.line_ids.filtered(lambda x: x.account_id.internal_group == 'expense').mapped('balance'))
        explained = sum(self.env['ncollection.construction.expense'].sudo().search(
            [('move_id', '=', entry.id), ('state', '!=', 'cancelled')]).mapped('amount_untaxed'))
        if self.company_id.currency_id.compare_amounts(explained, cost) > 0:
            raise RowError(self.env._("Entry %(entry)s holds only %(cost)s of cost.", entry=entry.name,
                                      cost=self.company_id.currency_id.format(cost)))
        self._approve_opening(expense)
        self._remember(expense, first['ref'])
        return True

    def _import_custodies(self, rows):
        _number, v = rows[0]
        if self._known('ncollection.construction.custody', v['ref']):
            return False
        partner, amount = self._partner(v['partner'], self.env._("Holder")), self._number(v['amount'],
                                                                                          self.env._("Amount"))
        account = self.env['ncollection.construction.policy']._for(self.company_id, None,
                                                                   'custody_account_id').custody_account_id
        ledger = sum(self.env['account.move.line'].sudo().search([
            ('account_id', '=', account.id), ('partner_id', '=', partner.id),
            ('parent_state', '=', 'posted')]).mapped('balance'))
        Custody = self.env['ncollection.construction.custody'].sudo()
        followed = sum(Custody.search([('partner_id', '=', partner.id), ('company_id', '=', self.company_id.id),
                                       ('state', '=', 'approved')]).mapped('balance')) \
            + sum(Custody.search([('partner_id', '=', partner.id), ('company_id', '=', self.company_id.id),
                                  ('state', '=', 'submitted'), ('is_opening', '=', True)]).mapped('amount'))
        if self.company_id.currency_id.compare_amounts(amount + followed, ledger) > 0:
            raise RowError(self.env._(
                "The ledger shows %(ledger)s for this holder, and %(followed)s is already followed here.",
                ledger=self.company_id.currency_id.format(ledger),
                followed=self.company_id.currency_id.format(followed)))
        custody = Custody.create({
            'project_id': self._project(v).id, 'partner_id': partner.id, 'amount': amount, 'is_opening': True,
            'purpose': str(v.get('purpose') or self.env._("Opening balance")), 'site': v.get('site') or False,
            'date': self._date(v.get('date'), self.env._("Date"), fields.Date.context_today(self)),
            'due_date': self._date(v.get('due_date'), self.env._("Settle by"))})
        self._approve_opening(custody, balance=True)
        self._remember(custody, v['ref'])
        return True

    def _import_payments(self, rows):
        _number, v = rows[0]
        Request = self.env['ncollection.construction.payment.request']
        if self._known(Request._name, v['ref']):
            return False
        partner = self._partner(v['partner'], self.env._("Pay to"))
        bill = self._one(self.env['account.move'].search([
            ('move_type', '=', 'in_invoice'), ('state', '=', 'posted'), ('company_id', '=', self.company_id.id), '|',
            ('name', '=', str(v['bill'])),
            '&', ('ref', '=', str(v['bill'])), ('commercial_partner_id', '=', partner.commercial_partner_id.id)],
            limit=2), v['bill'], self.env._("Bill"))
        paid = plain(v.get('paid')) in ('1', 'yes', 'true', 'paid', 'نعم', 'مدفوع')
        if paid and not bill.currency_id.is_zero(bill.amount_residual) \
                and bill.amount_total - bill.amount_residual < self._number(v['amount'], self.env._("Amount")):
            raise RowError(self.env._("%s is marked as paid and the bill is not paid in the books.", bill.name))
        request = Request.sudo().create({
            'kind': 'supplier', 'project_id': self._project(v).id, 'partner_id': partner.id,
            'amount': self._number(v['amount'], self.env._("Amount")),
            'purpose': str(v['purpose']), 'move_id': bill.id,
            'date': self._date(v.get('date'), self.env._("Date"), fields.Date.context_today(self)),
            'is_opening': True, 'opening_paid': paid})
        if paid:
            self._approve_opening(request)
        self._remember(request, v['ref'])
        return True

    def _import_certified(self, rows):
        """Quantities certified before this system: an opening measurement and an opening certificate."""
        first = rows[0][1]
        Certificate = self.env['ncollection.construction.certificate'].sudo()
        if self._known(Certificate._name, first['ref']):
            return False
        contract, lines = self._contract(first).sudo(), []
        contract._construction_lock()
        if contract.state != 'approved':
            raise RowError(self.env._("The contract is not in force."))
        if contract.certificate_ids.filtered(lambda c: not c.is_opening and c.state != 'cancelled'):
            raise RowError(self.env._("Bring in the history before the first new certificate."))
        self.env['ncollection.construction.recognition']._refuse_late_opening(contract)
        for number, v in rows:
            try:
                lines.append((self._item(contract, v['item']).id, self._number(v['quantity'], self.env._("Quantity"))))
            except RowError as error:
                raise RowError(error.args[0], number) from None
        date = self._date(first.get('date'), self.env._("Date"), contract.date)
        opening = self.env['ncollection.construction.measurement'].sudo().create({
            'contract_id': contract.id, 'date': date, 'is_opening': True,
            'note': self.env._("Certified before this system"),
            'line_ids': [(0, 0, {'item_id': item, 'quantity': quantity, 'accepted_qty': quantity}) for item,
                         quantity in lines]})
        balances = {'opening_%s' % name: self._number(first.get(name), name) for name in ('retention', 'advance')}
        certificate = Certificate.create({
            'contract_id': contract.id, 'date': date, 'is_opening': True, 'retention_percent': 0.0,
            'opening_measurement_id': opening.id, **balances,
            'line_ids': [(0, 0, {'item_id': item, 'quantity': quantity}) for item, quantity in lines]})
        certificate.write({'retention_percent': 0.0, 'advance_amount': 0.0, 'tax_ids': [(5, 0, 0)]})
        if min(balances.values()) < 0 or contract.currency_id.compare_amounts(
                sum(balances.values()), certificate.gross_amount + contract.advance_amount) > 0:
            raise RowError(self.env._("The retention and the advance do not fit the work certified before."))
        for document in (opening, certificate):
            if not self.company_id.sudo().nc_construction_segregation:
                document._before_approved()         # while it is still a draft, so it does not count itself
            self._approve_opening(document, balance=True)
        if certificate.state == 'approved':
            certificate._after_approved()
        self._remember(certificate, first['ref'])
        return True


class ConstructionImportColumn(models.Model):
    _name = 'ncollection.construction.import.column'
    _description = 'Imported column'
    _order = 'position'

    import_id = fields.Many2one('ncollection.construction.import', required=True, index=True, ondelete='cascade')
    kind = fields.Selection(related='import_id.kind')
    position = fields.Integer(readonly=True)
    title = fields.Char(string='Column in the file', readonly=True)
    field = fields.Selection(selection='_selection_field', string='Is')
    status = fields.Selection([('matched', 'Matched'), ('unsure', 'Your choice is needed'), ('ignored', 'Ignored')],
                              default='ignored')

    @api.model
    def _selection_field(self):
        labels = {}
        for _kind, (_label, _group, columns) in self.env['ncollection.construction.import']._specs().items():
            for field, label, _required, _synonyms in columns:
                labels.setdefault(field, label)
        return list(labels.items())

    def write(self, vals):
        if 'import_id' in vals:
            raise AccessError(self.env._("Your Construction role does not allow this."))
        result = super().write(vals)
        if 'field' in vals or 'status' in vals:
            self.import_id.sudo().filtered(lambda i: i.state == 'checked').state = 'draft'
        return result

    @api.onchange('field')
    def _onchange_field(self):
        self.status = 'matched' if self.field else 'ignored'


class ConstructionImportError(models.Model):
    _name = 'ncollection.construction.import.error'
    _description = 'Import error'
    _order = 'row, id'

    import_id = fields.Many2one('ncollection.construction.import', required=True, index=True, ondelete='cascade')
    row = fields.Integer(readonly=True)
    message = fields.Char(readonly=True)
