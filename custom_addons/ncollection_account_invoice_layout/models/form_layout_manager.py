# -*- coding: utf-8 -*-
"""Requirement 08: the visual Field Manager of Form Layout & Field Management.

ROOT CAUSE OF THE EMPTY SCREEN. The configuration was a plain one2many of saved rows: a new layout had none, so the
Fields tab showed only "Add a line" until someone found and pressed "Load Fields, Tabs and Columns". Nothing was wrong
with the stored model; the screen simply showed what was stored instead of what the form HAS.

NOW. ``nc_manager_data`` discovers, every time it is opened, the fields, tabs and invoice-line columns of the REAL
effective form of this document type (Odoo's own ``get_views`` with every installed module's inheritance, before our
layout is applied), and merges the saved choices over them. ``nc_manager_save`` stores the whole arrangement in one
call, validated by the same rules as before (protected fields never hidden, defaults only where safe, a field that
is not on the form refused). The stored model, ``apply_layout`` and its view cache are unchanged.

Access: reading and saving both require WRITE access to the layout (Accounting Manager / workspace administrator, the
layout's own ACL and company rule); the discovery runs on the user's own view, never sudo.
"""
import logging

from psycopg2 import IntegrityError

from odoo import Command, api, models
from odoo.exceptions import ValidationError
from odoo.tools.safe_eval import safe_eval

from .form_layout import DEFAULTABLE, LINES_OF, MOVE_FORM_TYPES, PROTECTED

_logger = logging.getLogger(__name__)
HIDDEN_CONTAINERS = ('button_box',)
NOISE_CLASSES = ('alert', 'text-warning', 'oe_button_box', 'o_attachment_preview')
NOISE_WIDGETS = ('statinfo', 'statusbar', 'x2many_buttons', 'actionable_errors', 'payment',
                 'account-tax-totals-field', 'receipt_selector')


class FormLayoutManager(models.Model):
    _inherit = 'ncollection.form.layout'

    # ------------------------------------------------------------------ discovery
    def _nc_section_of(self, node, arch):
        """A readable name for where a field sits: its tab, else its group title, else the main area."""
        for ancestor in node.iterancestors():
            if ancestor.tag == 'page':
                return ancestor.get('string') or ancestor.get('name') or ''
            if ancestor.tag == 'header':
                return self.env._("Header")
        for ancestor in node.iterancestors():
            if ancestor.tag == 'group' and ancestor.get('string'):
                return ancestor.get('string')
        return self.env._("Main")

    def _nc_invisible(self, expression, attribute_values):
        """True when ``expression`` (an ``invisible`` attribute) is ALWAYS true for this document type."""
        expression = (expression or '').strip()
        if not expression:
            return False
        if expression in ('1', 'True', 'true'):
            return True
        if expression in ('0', 'False', 'false'):
            return False
        try:
            return bool(safe_eval(expression, dict(attribute_values)))
        except Exception:  # noqa: BLE001 - depends on the record (or a name we do not know): sometimes shown
            return False

    def _nc_decidably_shown(self, expression, values):
        """True when ``expression`` is empty or evaluates to False from the document type alone."""
        expression = (expression or '').strip()
        if not expression or expression in ('0', 'False', 'false'):
            return True
        try:
            return not safe_eval(expression, dict(values))
        except Exception:  # noqa: BLE001 - depends on the record
            return False

    def _nc_node_shown(self, node, arch):
        """Whether a user can ever see ``node`` on this document type's form, and it is a real input (not a smart
        button counter, an alert, a status bar or a helper)."""
        values = {'move_type': self.form_type if self.form_type in MOVE_FORM_TYPES else False, 'context': {},
                  'parent': {}}
        if node.get('widget') in NOISE_WIDGETS or self._nc_invisible(node.get('invisible'), values):
            return False
        if node.tag == 'field':
            # shown only once the system has filled it ("not <itself>": an origin, an alert, a widget value)
            if (node.get('invisible') or '').replace(' ', '') == 'not%s' % node.get('name'):
                return False
            # a line table is arranged as a Tab (and its columns), not as a field
            field = self.env[self._nc_model()]._fields.get(node.get('name'))
            if field is not None and field.type == 'one2many':
                return False
        for ancestor in node.iterancestors():
            if ancestor is arch:
                break
            if ancestor.tag == 'header' or ancestor.get('name') in HIDDEN_CONTAINERS:
                return False
            if any(css in (ancestor.get('class') or '').split() for css in NOISE_CLASSES) \
                    or 'alert' in (ancestor.get('class') or ''):
                return False
            if self._nc_invisible(ancestor.get('invisible'), values):
                return False
        return True

    def _nc_discover(self):
        """[{kind, name, original_label, section, help}] in the form's own order (fields, then tabs, then columns)."""
        self.ensure_one()
        model = self._nc_model()
        Model = self.env[model]
        arch = self._nc_form_arch()
        found, seen = [], set()
        # the visible caption of a field is often a separate <label for=...> ("Customer" for partner_id)
        labels = {}
        for label in arch.iter('label'):
            if label.get('for') and label.get('string') and label.get('for') not in labels \
                    and self._nc_node_shown(label, arch):
                labels[label.get('for')] = label.get('string')
        # A field may sit in the form twice (one node per document family, each with its own condition). The node
        # that is UNCONDITIONALLY shown wins over one whose visibility depends on the record, so its group (and its
        # place in that group) is the one the user sees - otherwise an order number from the other group would move
        # the field when nobody moved it.
        best = {}
        for position, node in enumerate(arch.iter('field')):
            name = node.get('name')
            if (not name or name not in Model._fields
                    or any(a.tag in ('list', 'kanban', 'form') for a in node.iterancestors() if a is not arch)
                    or not self._nc_node_shown(node, arch)):
                continue
            values = {'move_type': self.form_type if self.form_type in MOVE_FORM_TYPES else False}
            conditional = any(
                not self._nc_decidably_shown(element.get('invisible'), values)
                for element in [node, *[a for a in node.iterancestors() if a is not arch]])
            certainty = 1 if conditional else 2
            if name not in best or certainty > best[name][0]:
                best[name] = (certainty, position, node)
        for name, (_certainty, _position, node) in sorted(best.items(), key=lambda kv: kv[1][1]):
            seen.add(('field', name))
            field = Model._fields[name]
            found.append({'kind': 'field', 'name': name,
                          'original_label': node.get('string') or labels.get(name) or field.string,
                          'section': self._nc_section_of(node, arch), 'help': field.help or '',
                          'type': field.type, 'relation': field.comodel_name or False})
        for page in arch.iter('page'):
            name = page.get('name')
            if name and ('tab', name) not in seen and self._nc_node_shown(page, arch):
                seen.add(('tab', name))
                found.append({'kind': 'tab', 'name': name, 'original_label': page.get('string') or name,
                              'section': '', 'help': '', 'type': False, 'relation': False})
        if model in LINES_OF:
            lines_field, line_model = LINES_OF[model]
            Line = self.env[line_model]
            for node in arch.xpath("//field[@name='%s']/list/field" % lines_field):
                name = node.get('name')
                if name in Line._fields and ('line_column', name) not in seen and node.get(
                        'column_invisible') not in ('1', 'True', 'true'):
                    seen.add(('line_column', name))
                    field = Line._fields[name]
                    found.append({'kind': 'line_column', 'name': name,
                                  'original_label': node.get('string') or field.string, 'section': '',
                                  'help': field.help or '', 'type': field.type,
                                  'relation': field.comodel_name or False})
        return found

    def _nc_rules(self, kind, name):
        model = self._nc_model()
        if kind == 'line_column':
            model = LINES_OF[model][1]
        protected = kind != 'tab' and name in PROTECTED.get(model, set())
        defaultable = kind != 'tab' and name in DEFAULTABLE.get(model, set())
        if protected:
            restriction = self.env._("Required for the accounting: it can be renamed or moved, never hidden.")
        elif kind != 'tab' and not defaultable:
            restriction = self.env._("No default: it would decide a tax, an account or a posting.")
        else:
            restriction = ''
        return protected, defaultable, restriction

    def nc_manager_data(self):
        """Everything the Field Manager shows, already populated from the real form."""
        self.ensure_one()
        self.check_access('write')
        saved = {(item.kind, item.name): item for item in self.item_ids}
        rows = []
        for position, found in enumerate(self._nc_discover()):
            item = saved.get((found['kind'], found['name']))
            protected, defaultable, restriction = self._nc_rules(found['kind'], found['name'])
            default_display = ''
            if item and item.default_value and found['type'] == 'many2one':
                record = self.env[found['relation']].browse(int(item.default_value)).exists() \
                    if item.default_value.isdigit() else False
                default_display = record.display_name if record else ''
            rows.append(dict(found, **{
                'label': (item.label or '') if item else '',
                'hidden': bool(item and item.hidden and not protected),
                'sequence': item.sequence if item else (position + 1) * 10,
                'default_value': (item.default_value or '') if item else '',
                'default_display': default_display,
                'protected': protected, 'defaultable': defaultable, 'restriction': restriction,
                'saved': bool(item),
            }))
        rows.sort(key=lambda r: ({'field': 0, 'tab': 1, 'line_column': 2}[r['kind']], r['sequence']))
        return {
            'form_type': self.form_type, 'title': dict(self._fields['form_type']._description_selection(self.env))[
                self.form_type],
            'is_move': self.is_move, 'items': rows,
        }

    def nc_manager_save(self, items):
        """Store the whole arrangement: [{kind, name, label, hidden, default_value}] in display order per kind."""
        self.ensure_one()
        self.check_access('write')
        if not isinstance(items, list):
            raise ValidationError(self.env._("Nothing to save."))
        known = {(f['kind'], f['name']): f for f in self._nc_discover()}
        commands, counters = [Command.clear()], {'field': 0, 'tab': 0, 'line_column': 0}
        for row in items:
            if not isinstance(row, dict):
                raise ValidationError(self.env._("Invalid layout."))
            key = (row.get('kind'), row.get('name'))
            if key not in known:
                raise ValidationError(self.env._("%s is not on this form.", row.get('name')))
            counters[key[0]] += 10
            label = (row.get('label') or '').strip()[:120]
            commands.append(Command.create({
                'kind': key[0], 'name': key[1], 'original_label': known[key]['original_label'],
                'label': label if label != known[key]['original_label'] else False,
                'hidden': bool(row.get('hidden')),
                'sequence': counters[key[0]],
                'default_value': (str(row.get('default_value')).strip() if row.get('default_value') not in (
                    None, False, '') else False),
            }))
        self.write({'item_ids': commands})       # every item is validated by FormLayoutItem._check_item
        return self.nc_manager_data()

    def action_reset_layout(self):
        """Reset to the document's standard form (labels, visibility, order, defaults); line settings too."""
        return self.action_reset()

    @api.model
    def nc_ensure_layouts(self):
        """One layout per document type in the current company (opening the menu never shows an empty list)."""
        self.check_access('create')
        have = set(self.search([('company_id', '=', self.env.company.id)]).mapped('form_type'))
        missing = [code for code, _label in self._fields['form_type'].selection if code not in have
                   and self._nc_available(code)]
        for code in missing:
            try:
                with self.env.cr.savepoint():
                    self.create({'company_id': self.env.company.id, 'form_type': code})
            except IntegrityError:
                _logger.info("Form layout %s already created by a concurrent request", code)
        return True


class FormLayoutDisplayName(models.Model):
    _inherit = 'ncollection.form.layout'

    @api.depends('form_type')
    def _compute_display_name(self):
        """The breadcrumb reads "Customer Invoice", never the technical code."""
        labels = dict(self._fields['form_type']._description_selection(self.env))
        for layout in self:
            layout.display_name = labels.get(layout.form_type) or ''
